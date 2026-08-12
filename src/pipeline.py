"""
pipeline.py — Orquestación, validación y persistencia.

Encadena extract → staging → profiling → transform → validate → load.
Ejecuta 18 pruebas automáticas ANTES de escribir nada en disco: es preferible
fallar ruidosamente a persistir una tabla corrupta que después alimentaría los
gráficos y el modelo sin que nadie lo note.

Uso:
    python src/pipeline.py            # usa el snapshot de data/raw si existe
    python src/pipeline.py --refresh  # fuerza nueva extracción desde la API
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import pandas as pd

try:
    from etl import get_raw
    from profiling import run_profiling
    from staging import build_staging
    from transform import REALIZED_STATUSES, transform
except ImportError:  # ejecutado como paquete: from src.pipeline import run
    from src.etl import get_raw
    from src.profiling import run_profiling
    from src.staging import build_staging
    from src.transform import REALIZED_STATUSES, transform

ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"

REQUIRED_COLUMNS = [
    "order_id", "user_id", "country", "product_id", "product_name",
    "category", "price_segment", "quantity", "unit_price", "revenue",
]


# ─── Validación ──────────────────────────────────────────────────────────────

class Check:
    """Una prueba con nombre, resultado y severidad.

    `blocking=True` detiene el pipeline. Se reserva para lo que corrompería el
    análisis aguas abajo: columnas faltantes, revenue mal calculado, grano
    duplicado. Las no bloqueantes advierten sin abortar.
    """

    def __init__(self, name: str, passed: bool, detail: str = "", blocking: bool = True):
        self.name, self.passed = name, bool(passed)
        self.detail, self.blocking = detail, blocking

    def __repr__(self) -> str:
        icon = "OK  " if self.passed else ("FAIL" if self.blocking else "WARN")
        return f"[{icon}] {self.name}" + (f" — {self.detail}" if self.detail else "")


def validate(df: pd.DataFrame, staging: dict[str, pd.DataFrame]) -> list[Check]:
    """18 pruebas sobre la tabla maestra antes de persistirla."""
    checks: list[Check] = []
    add = checks.append
    stg = staging["stg_order_lines"]

    # --- Estructura -----------------------------------------------------
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    add(Check("1. Columnas requeridas presentes", not missing, f"faltan {missing}"))
    add(Check("2. Tabla no vacía", len(df) > 0, f"{len(df)} filas"))
    add(Check("3. Grano único (order_id, product_id)",
              not df.duplicated(["order_id", "product_id"]).any(),
              f"{int(df.duplicated(['order_id', 'product_id']).sum())} duplicados"))

    # --- Integridad de claves -------------------------------------------
    add(Check("4. order_id sin nulos", df["order_id"].notna().all()))
    add(Check("5. user_id sin nulos", df["user_id"].notna().all()))
    add(Check("6. product_id sin nulos", df["product_id"].notna().all()))
    add(Check("7. Ninguna orden perdida en la limpieza",
              df["order_id"].nunique() == stg["order_id"].nunique(),
              f"{df['order_id'].nunique()} de {stg['order_id'].nunique()}"))

    # --- Enriquecimiento sin pérdidas -----------------------------------
    add(Check("8. country resuelto en todas las líneas", df["country"].notna().all(),
              f"{int(df['country'].isna().sum())} nulos"))
    add(Check("9. category resuelto en todas las líneas", df["category"].notna().all(),
              f"{int(df['category'].isna().sum())} nulos"))
    add(Check("10. El join no duplicó filas",
              len(df) == int(stg["quantity"].notna().sum()),
              f"{len(df)} vs {int(stg['quantity'].notna().sum())} esperadas"))

    # --- Coherencia de valores ------------------------------------------
    add(Check("11. quantity > 0 en todas las líneas", (df["quantity"] > 0).all()))
    add(Check("12. unit_price > 0 en todas las líneas", (df["unit_price"] > 0).all()))
    add(Check("13. quantity sin nulos tras la limpieza", df["quantity"].notna().all()))

    # --- La prueba central ----------------------------------------------
    # Recalcula revenue desde cero y lo compara con lo persistido. Detecta
    # corrupción por joins mal hechos, reasignaciones accidentales o cualquier
    # transformación posterior que tocara la columna sin querer — errores que
    # no se ven mirando la tabla.
    recomputed = (df["unit_price"] * df["quantity"]).round(2)
    max_diff = float((recomputed - df["revenue"]).abs().max())
    add(Check("14. revenue == unit_price × quantity (recalculado)",
              max_diff < 0.01, f"desviación máxima {max_diff}"))
    add(Check("15. revenue sin nulos ni negativos",
              df["revenue"].notna().all() and (df["revenue"] >= 0).all()))
    add(Check("16. revenue_net <= revenue",
              (df["revenue_net"] <= df["revenue"] + 0.01).all()))

    # --- Reglas de negocio ----------------------------------------------
    valid = {"Economy", "Mid", "Premium"}
    found = set(df["price_segment"].dropna().unique())
    add(Check("17. price_segment solo con valores válidos", found <= valid,
              f"inesperados: {found - valid}"))
    realized_ok = (df.loc[df["is_realized"], "status"].isin(REALIZED_STATUSES).all()
                   and not df.loc[df["is_realized"], "is_cancelled"].any())
    add(Check("18. is_realized coherente con status", realized_ok))

    return checks


def report_and_gate(checks: list[Check]) -> None:
    """Imprime el informe y aborta si falló alguna prueba bloqueante."""
    print("\n─── VALIDACIÓN ───")
    for c in checks:
        print(f"  {c!r}")

    failed = [c for c in checks if not c.passed and c.blocking]
    print(f"\n  {sum(c.passed for c in checks)}/{len(checks)} pruebas OK")

    if failed:
        print("\nPipeline abortado: hay validaciones bloqueantes en rojo.")
        print("No se escribe nada en disco — una tabla corrupta silenciosa es")
        print("peor que un pipeline que falla ruidosamente.")
        sys.exit(1)


# ─── Persistencia ────────────────────────────────────────────────────────────

def load(df: pd.DataFrame, out_dir: Path = PROCESSED_DIR) -> dict[str, Path]:
    """Persiste la tabla maestra en tres formatos.

    SQLite y Parquet cubren lo que exige el enunciado; el CSV se añade para que
    la tabla sea inspeccionable sin ninguna herramienta. Parquet conserva los
    tipos (fechas, booleanos); SQLite y CSV no del todo — por eso los tres.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "db": out_dir / "orders_enriched.db",
        "parquet": out_dir / "orders_enriched.parquet",
        "csv": out_dir / "orders_enriched.csv",
    }
    with sqlite3.connect(paths["db"]) as conn:
        df.to_sql("orders_enriched", conn, if_exists="replace", index=False)
    df.to_parquet(paths["parquet"], index=False)
    df.to_csv(paths["csv"], index=False, encoding="utf-8")

    print("\n─── PERSISTENCIA ───")
    for fmt, p in paths.items():
        print(f"  {fmt:<8} {p.relative_to(ROOT)}  ({p.stat().st_size / 1024:.0f} KB)")
    return paths


# ─── Orquestación ────────────────────────────────────────────────────────────

def run(refresh: bool = False, profile: bool = True) -> pd.DataFrame:
    print("═══ EXTRACT ═══")
    raw = get_raw(refresh=refresh)

    print("\n═══ STAGING ═══")
    staging = build_staging(raw)

    if profile:
        print("\n═══ PROFILING ═══")
        run_profiling(staging)

    print("\n═══ TRANSFORM ═══")
    df, log = transform(staging)
    for k, v in log.items():
        print(f"  {k:<34} {v:,}" if isinstance(v, (int, float)) else f"  {k:<34} {v}")

    print("\n═══ VALIDATE ═══")
    report_and_gate(validate(df, staging))

    print("\n═══ LOAD ═══")
    load(df)

    print(f"\nTabla maestra lista: {df.shape[0]} líneas × {df.shape[1]} columnas · "
          f"revenue realizado ${log['revenue_realizado']:,.2f}")
    return df


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline ETL completo")
    parser.add_argument("--refresh", action="store_true",
                        help="Fuerza nueva extracción desde la API")
    parser.add_argument("--no-profile", action="store_true",
                        help="Omite el informe de auditoría")
    args = parser.parse_args()
    run(refresh=args.refresh, profile=not args.no_profile)
