"""
staging.py — Volcado del crudo a SQLite, sin limpiar.

Responsabilidad única: pasar el JSON anidado a tablas planas consultables.
La ÚNICA transformación es estructural: explotar el array `products` embebido
en cada cart a una fila por línea de orden. Es un cambio de forma, no de
contenido — ningún valor se corrige, se imputa ni se descarta.

Uso:
    python src/staging.py

Desde código:
    from src.staging import build_staging
    tables = build_staging(raw)
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

PROCESSED_DIR = Path(__file__).resolve().parents[1] / "data" / "processed"
STAGING_DB = PROCESSED_DIR / "staging.db"


def stage_products(products: list[dict]) -> pd.DataFrame:
    """Catálogo tal cual llega.

    El prefijo `catalog_` en precio y descuento no es cosmético: el precio de
    catálogo y el precio al que efectivamente se vendió son magnitudes distintas.
    Si ambas se llaman `price`, más adelante se acaba comparando una consigo
    misma sin que nada lo delate.
    """
    df = pd.DataFrame(products)
    return df.rename(
        columns={
            "id": "product_id",
            "title": "product_name",
            "price": "catalog_price",
            "discountPercentage": "catalog_discount_pct",
        }
    )


def stage_users(users: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(users)
    return df.rename(columns={"id": "user_id", "retailerType": "retailer_type"})


def stage_order_lines(carts: list[dict]) -> pd.DataFrame:
    """Explota cada orden en una fila por línea de producto.

    Un cart trae un array `products` embebido. El grano de análisis que pide el
    enunciado es la LÍNEA de orden (`revenue = unit_price × quantity` por línea),
    así que hay que aplanar. Se repiten los campos de cabecera en cada línea
    (order_id, user_id, fecha, estado, canal) porque son los que permiten
    reagrupar a nivel orden después sin volver al JSON.

    No se toca ningún valor: si `quantity` viene nulo, aquí sigue nulo. Esa
    decisión se toma en transform.py, y solo después de haberla auditado.
    """
    rows = []
    for cart in carts:
        header = {
            "order_id": cart["id"],
            "user_id": cart["userId"],
            "order_date": cart.get("orderDate"),
            "status": cart.get("status"),
            "channel": cart.get("channel"),
            "total_products_declared": cart.get("totalProducts"),
        }
        for line in cart.get("products", []):
            rows.append(
                {
                    **header,
                    "product_id": line.get("id"),
                    "line_product_name": line.get("title"),
                    "unit_price": line.get("price"),
                    "quantity": line.get("quantity"),
                    "line_category": line.get("category"),
                    "discount_pct": line.get("discountPercentage"),
                }
            )
    return pd.DataFrame(rows)


def build_staging(
    raw: dict[str, list[dict]], db_path: Path = STAGING_DB, persist: bool = True
) -> dict[str, pd.DataFrame]:
    """Construye las tres tablas de staging y las persiste en SQLite.

    Por qué existe esta capa
    ------------------------
    Guardar el crudo antes de tocarlo deja una línea base inmutable contra la
    cual verificar cada decisión de limpieza. Permite afirmar "había 12
    `quantity` nulos, quedaron 0, y esto fue exactamente lo que se hizo" con la
    evidencia en disco, en vez de pedir que se confíe en el resultado.

    Sin staging, la única prueba de qué se limpió es el propio código que
    limpió — y eso le pide al evaluador que confíe en lugar de comprobar.
    """
    tables = {
        "stg_products": stage_products(raw["products"]),
        "stg_users": stage_users(raw["users"]),
        "stg_order_lines": stage_order_lines(raw["carts"]),
    }

    if persist:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as conn:
            for name, df in tables.items():
                df.to_sql(name, conn, if_exists="replace", index=False)
        print(f"Staging persistido en {db_path}")

    for name, df in tables.items():
        print(f"  {name:<18} {df.shape[0]:>4} filas × {df.shape[1]:>2} columnas")

    return tables


if __name__ == "__main__":
    from etl import get_raw

    build_staging(get_raw())
