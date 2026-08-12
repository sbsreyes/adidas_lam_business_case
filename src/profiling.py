"""
profiling.py — Auditoría de calidad ANTES de transformar.

Responsabilidad única: medir el estado del dato crudo y reportarlo. No corrige
nada. Su salida es la evidencia que justifica cada decisión de limpieza que
toma transform.py.

El orden importa: auditar después de limpiar solo demuestra que la limpieza
corrió — no que hiciera falta, ni que el criterio fuera el correcto.

Uso:
    python src/profiling.py
"""

from __future__ import annotations

import pandas as pd

# Reglas de negocio contra las que se contrasta el crudo.
# Se escriben aunque hoy no encuentren nada: una regla que no dispara documenta
# que la condición fue verificada; su ausencia documenta solo que no se miró.
IMPOSSIBLE_RULES = {
    "quantity <= 0": lambda d: d["quantity"].notna() & (d["quantity"] <= 0),
    "unit_price <= 0": lambda d: d["unit_price"].notna() & (d["unit_price"] <= 0),
    "discount_pct fuera de [0,100]": lambda d: d["discount_pct"].notna()
    & ~d["discount_pct"].between(0, 100),
}


def profile_nulls(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """Nulos por columna, con su peso relativo."""
    n = len(df)
    nulls = df.isna().sum()
    return (
        pd.DataFrame({"tabla": name, "nulos": nulls, "pct": (nulls / n * 100).round(2)})
        .query("nulos > 0")
        .sort_values("nulos", ascending=False)
    )


def profile_duplicates(
    products: pd.DataFrame, order_lines: pd.DataFrame
) -> pd.DataFrame:
    """Duplicados verificados por varios criterios, no por uno solo.

    El README de la API afirma que hay "~3 productos duplicados en el catálogo".
    Se comprueba por `product_id`, por `sku` y por la terna de negocio
    (nombre, marca, precio): un mismo producto cargado dos veces tendría ids
    distintos pero atributos idénticos, así que chequear solo el id no bastaría.

    Verificar y reportar cero es un resultado, no la ausencia de uno.
    """
    checks = [
        ("stg_products", "product_id", products.duplicated("product_id").sum()),
        ("stg_products", "sku", products.duplicated("sku").sum()),
        (
            "stg_products",
            "(product_name, brand, catalog_price)",
            products.duplicated(["product_name", "brand", "catalog_price"]).sum(),
        ),
        (
            "stg_order_lines",
            "(order_id, product_id)",
            order_lines.duplicated(["order_id", "product_id"]).sum(),
        ),
    ]
    return pd.DataFrame(checks, columns=["tabla", "criterio", "duplicados"])


def profile_orphans(
    order_lines: pd.DataFrame, products: pd.DataFrame, users: pd.DataFrame
) -> pd.DataFrame:
    """Líneas que referencian un producto o un retailer inexistente.

    Determina si el enriquecimiento puede ser un LEFT JOIN seguro o si un INNER
    JOIN estaría borrando ventas. Se mide antes de elegir el tipo de join, no
    después de haberlo escrito.
    """
    return pd.DataFrame(
        [
            ("product_id sin catálogo",
             int((~order_lines["product_id"].isin(products["product_id"])).sum())),
            ("user_id sin retailer",
             int((~order_lines["user_id"].isin(users["user_id"])).sum())),
        ],
        columns=["chequeo", "lineas"],
    )


def profile_impossible(order_lines: pd.DataFrame) -> pd.DataFrame:
    """Valores imposibles según las reglas declaradas arriba."""
    rows = [(rule, int(fn(order_lines).sum())) for rule, fn in IMPOSSIBLE_RULES.items()]
    return pd.DataFrame(rows, columns=["regla", "violaciones"])


def profile_null_pattern(order_lines: pd.DataFrame, column: str = "quantity") -> dict:
    """Dispersión de los nulos: ¿concentrados o repartidos?

    Contar nulos es trivial; lo que decide qué hacer con ellos es cómo se
    reparten. Doce nulos en un solo canal serían un fallo sistemático de reporte,
    y descartarlos eliminaría ese canal del análisis. Repartidos entre
    categorías, canales y estados —patrón compatible con MCAR— descartarlos no
    sesga ningún segmento.
    """
    nulls = order_lines[order_lines[column].isna()]
    if nulls.empty:
        return {"nulos": 0}
    return {
        "nulos": len(nulls),
        "pct_lineas": round(len(nulls) / len(order_lines) * 100, 2),
        "ordenes_afectadas": nulls["order_id"].nunique(),
        "categorias": nulls["line_category"].nunique(),
        "canales": nulls["channel"].nunique(),
        "estados": nulls["status"].nunique(),
        "mediana_quantity_global": float(order_lines[column].median()),
    }


def run_profiling(tables: dict[str, pd.DataFrame]) -> dict:
    """Ejecuta la auditoría completa e imprime el informe."""
    products, users, lines = (
        tables["stg_products"], tables["stg_users"], tables["stg_order_lines"]
    )

    report = {
        "nulls": pd.concat([
            profile_nulls(products, "stg_products"),
            profile_nulls(users, "stg_users"),
            profile_nulls(lines, "stg_order_lines"),
        ]),
        "duplicates": profile_duplicates(products, lines),
        "orphans": profile_orphans(lines, products, users),
        "impossible": profile_impossible(lines),
        "null_pattern": profile_null_pattern(lines),
    }

    print("\n─── NULOS ───")
    print(report["nulls"].to_string() if len(report["nulls"]) else "Sin nulos")
    print("\n─── DUPLICADOS ───")
    print(report["duplicates"].to_string(index=False))
    print("\n─── HUÉRFANOS ───")
    print(report["orphans"].to_string(index=False))
    print("\n─── VALORES IMPOSIBLES ───")
    print(report["impossible"].to_string(index=False))
    print("\n─── PATRÓN DE NULOS EN quantity ───")
    for k, v in report["null_pattern"].items():
        print(f"  {k:<26} {v}")

    return report


if __name__ == "__main__":
    from etl import get_raw
    from staging import build_staging

    run_profiling(build_staging(get_raw(), persist=False))
