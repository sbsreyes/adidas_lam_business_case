"""
transform.py — Limpieza, cálculo de revenue, segmentación y enriquecimiento.

Es el único módulo que modifica el CONTENIDO del dato. Cada decisión que toma
está respaldada por una medición de profiling.py, no por un supuesto.

Uso:
    python src/transform.py
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Estados que cuentan como venta realizada. Solo `cancelled` queda fuera.
REALIZED_STATUSES = {"delivered", "shipped", "confirmed"}

# Cortes de segmento según el enunciado:
#   Economy < $50 · Mid $50–$200 · Premium > $200
ECONOMY_MAX = 50.0
PREMIUM_MIN = 200.0


# ─── Limpieza ────────────────────────────────────────────────────────────────

def clean_order_lines(lines: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Limpia las líneas y devuelve también el registro de lo que hizo.

    Decisión: se EXCLUYEN las 12 líneas con `quantity` nulo
    -------------------------------------------------------
    Sin cantidad no existe revenue: la fila no aporta a ninguna métrica del
    análisis. Profiling mostró que son 12 de 733 (1,64%), repartidas en 11
    órdenes, 3 categorías, los 3 canales y 4 estados —patrón compatible con
    MCAR— así que descartarlas no sesga ningún segmento. Y cada orden afectada
    conserva otras líneas válidas: no se pierde ninguna orden completa.

    La alternativa era imputar con la mediana (64 uds.), lo que habría fabricado
    del orden de $66.000 en ventas que nunca ocurrieron. En una métrica
    financiera el error por omisión es visible y acotado; el error por invención
    se disfraza de dato bueno y contamina todo lo que se construya encima.

    Los nulos de `stock`, `rating` y `email` se dejan como NaN: son atributos
    descriptivos, no entran en ninguna métrica, e imputarlos añadiría
    información inventada sin ganancia analítica.

    Normalización de texto: solo `strip()`. Los países vienen consistentes
    (`México`, `Perú` siempre con tilde); aplicar `title()` o quitar acentos
    introduciría discrepancias con el origen sin resolver ningún problema real.
    """
    before = len(lines)
    df = lines.copy()

    for col in ["status", "channel", "line_category", "line_product_name"]:
        if col in df.columns:
            df[col] = df[col].str.strip()

    dropped = df["quantity"].isna().sum()
    df = df[df["quantity"].notna()].copy()
    df["quantity"] = df["quantity"].astype(int)
    df["order_date"] = pd.to_datetime(df["order_date"], errors="coerce")

    log = {
        "lineas_antes": before,
        "lineas_descartadas_quantity_nula": int(dropped),
        "lineas_despues": len(df),
        "ordenes_antes": int(lines["order_id"].nunique()),
        "ordenes_despues": int(df["order_id"].nunique()),
    }
    return df, log


# ─── Métricas ────────────────────────────────────────────────────────────────

def add_revenue(df: pd.DataFrame) -> pd.DataFrame:
    """revenue = unit_price × quantity, con el precio REGISTRADO EN LA ORDEN.

    No se usa el precio de catálogo: lo que factura una línea es lo que se cobró
    en esa transacción. El enunciado lo define literalmente así.

    Se añaden `discount_amount` y `revenue_net` como columnas adicionales. El
    bruto es lo requerido; el neto es la cifra que le importa a negocio, y
    ofrecer ambas explícitas evita que alguien la recalcule mal después.
    """
    out = df.copy()
    out["revenue"] = (out["unit_price"] * out["quantity"]).round(2)
    out["discount_amount"] = (
        out["revenue"] * out["discount_pct"].fillna(0) / 100
    ).round(2)
    out["revenue_net"] = (out["revenue"] - out["discount_amount"]).round(2)
    return out


def add_price_segment(df: pd.DataFrame) -> pd.DataFrame:
    """Segmento de precio sobre el precio unitario de la TRANSACCIÓN.

    Sobre los bordes: el enunciado dice Economy < $50, Mid $50–$200,
    Premium > $200, pero no define a qué tramo pertenecen exactamente $50,00 y
    $200,00. Se asignan a `Mid` (intervalo cerrado en ambos extremos) y queda
    documentado: una ambigüedad resuelta en silencio es una ambigüedad que nadie
    puede auditar.

    Implementado con máscaras explícitas en vez de `pd.cut`, que esconde el
    criterio de los bordes en un parámetro `right=` fácil de pasar por alto.
    """
    out = df.copy()
    price = out["unit_price"]
    out["price_segment"] = np.select(
        [price < ECONOMY_MAX, price <= PREMIUM_MIN],
        ["Economy", "Mid"],
        default="Premium",
    )
    out.loc[price.isna(), "price_segment"] = np.nan
    return out


def add_status_flags(df: pd.DataFrame) -> pd.DataFrame:
    """Bandera `is_realized` en vez de filtrar las canceladas.

    Las 27 órdenes canceladas representan $533.851. Filtrarlas en el ETL habría
    eliminado la pregunta antes de poder formularla: su análisis por país resulta
    ser uno de los hallazgos principales, y la tasa de cancelación por cliente es
    una feature del modelo de la Parte 3. Se marcan, no se borran.
    """
    out = df.copy()
    out["is_realized"] = out["status"].isin(REALIZED_STATUSES)
    out["is_cancelled"] = out["status"].eq("cancelled")
    return out


def add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["order_year"] = out["order_date"].dt.year
    out["order_month"] = out["order_date"].dt.month
    out["order_yearmonth"] = out["order_date"].dt.to_period("M").astype(str)
    out["order_quarter"] = out["order_date"].dt.quarter
    return out


# ─── Enriquecimiento ─────────────────────────────────────────────────────────

def enrich(
    lines: pd.DataFrame, users: pd.DataFrame, products: pd.DataFrame
) -> pd.DataFrame:
    """Cruza las líneas con retailers (por `user_id`) y catálogo (por `product_id`).

    LEFT JOIN, no INNER: profiling verificó 0 huérfanos, así que hoy ambos dan el
    mismo resultado. Se usa LEFT porque si mañana entra una línea sin producto o
    sin retailer, LEFT la conserva con nulos y se ve; INNER la borraría en
    silencio. Una venta que desaparece sin dejar rastro es el peor modo de falla
    en una métrica financiera.

    `validate="many_to_one"` cubre el riesgo opuesto: si el catálogo tuviera un
    `product_id` repetido, el merge duplicaría filas e inflaría el revenue sin
    que nada avise. Con ese parámetro pandas lanza excepción en vez de mentir.
    """
    users_cols = users[["user_id", "country", "city", "retailer_type"]].copy()
    for col in ["country", "city", "retailer_type"]:
        users_cols[col] = users_cols[col].str.strip()

    products_cols = products[[
        "product_id", "product_name", "category", "brand", "catalog_price",
        "catalog_discount_pct", "stock", "rating", "sku",
    ]].copy()
    for col in ["product_name", "category", "brand", "sku"]:
        products_cols[col] = products_cols[col].str.strip()

    out = lines.merge(users_cols, on="user_id", how="left", validate="many_to_one")
    out = out.merge(products_cols, on="product_id", how="left", validate="many_to_one")

    # Distancia entre el precio cobrado y el de catálogo. Si sale 0 en todas las
    # líneas es un hallazgo sobre los datos, no un error: significaría que el
    # generador no modela negociación de precios.
    out["price_vs_catalog_pct"] = (
        (out["unit_price"] - out["catalog_price"]) / out["catalog_price"] * 100
    ).round(2)

    # La categoría llega por dos vías (línea de orden y catálogo). Se comprueba
    # que coincidan en vez de asumirlo; se conserva la del catálogo como canónica.
    out["category_mismatch"] = (
        out["line_category"].notna()
        & out["category"].notna()
        & (out["line_category"] != out["category"])
    )
    return out


# ─── Orquestación ────────────────────────────────────────────────────────────

COLUMN_ORDER = [
    "order_id", "user_id", "product_id",
    "country", "city", "retailer_type",
    "product_name", "category", "brand", "sku",
    "quantity", "unit_price", "discount_pct",
    "revenue", "discount_amount", "revenue_net", "price_segment",
    "order_date", "order_year", "order_month", "order_yearmonth", "order_quarter",
    "status", "channel", "is_realized", "is_cancelled",
    "catalog_price", "catalog_discount_pct", "price_vs_catalog_pct",
    "stock", "rating",
    "line_product_name", "line_category", "category_mismatch",
    "total_products_declared",
]


def transform(tables: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, dict]:
    """Pipeline completo: limpieza → métricas → enriquecimiento."""
    lines, log = clean_order_lines(tables["stg_order_lines"])
    lines = add_revenue(lines)
    lines = add_price_segment(lines)
    lines = add_status_flags(lines)
    lines = add_time_features(lines)

    enriched = enrich(lines, tables["stg_users"], tables["stg_products"])

    cols = [c for c in COLUMN_ORDER if c in enriched.columns]
    enriched = enriched[cols + [c for c in enriched.columns if c not in cols]]

    log["columnas_finales"] = enriched.shape[1]
    log["revenue_total"] = float(enriched["revenue"].sum().round(2))
    log["revenue_realizado"] = float(
        enriched.loc[enriched["is_realized"], "revenue"].sum().round(2))
    log["revenue_cancelado"] = float(
        enriched.loc[enriched["is_cancelled"], "revenue"].sum().round(2))
    return enriched, log


if __name__ == "__main__":
    from etl import get_raw
    from staging import build_staging

    df, log = transform(build_staging(get_raw(), persist=False))
    print(f"\norders_enriched: {df.shape[0]} filas × {df.shape[1]} columnas\n")
    for k, v in log.items():
        print(f"  {k:<34} {v:,}" if isinstance(v, (int, float)) else f"  {k:<34} {v}")
