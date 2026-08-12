"""
etl.py — Extracción paginada desde la API REST de SportRetail LAM.

Responsabilidad única: traer los datos crudos de la API y dejarlos en disco.
No limpia, no transforma, no valida reglas de negocio. Esa separación importa:
si la extracción mezclara lógica de limpieza, ante un fallo no se sabría si el
problema fue la red o el criterio.

Uso:
    python src/etl.py            # extrae y guarda snapshot en data/raw/
    python src/etl.py --refresh  # fuerza nueva extracción aunque exista snapshot

Desde código:
    from src.etl import get_raw
    raw = get_raw()
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import requests

BASE_URL = "http://localhost:8000"
RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"

# La API topa su `limit` por endpoint (200 en /products y /users, 300 en /carts).
# Se pide por debajo del tope para que la paginación sea real y quede probada,
# no un caso borde que nunca se ejercita.
PAGE_SIZE = 50

TIMEOUT = 10


# ─── Health ──────────────────────────────────────────────────────────────────

def check_health(base_url: str = BASE_URL) -> dict:
    """Verifica que la API responda antes de intentar extraer nada.

    Fallar aquí con un mensaje claro es mejor que arrastrar un ConnectionError
    a mitad de la paginación, donde no se distingue un servidor caído de un
    problema de red intermitente.
    """
    try:
        r = requests.get(f"{base_url}/health", timeout=TIMEOUT)
        r.raise_for_status()
    except requests.exceptions.ConnectionError as exc:
        raise RuntimeError(
            f"No hay respuesta en {base_url}. "
            "¿Está corriendo `python api/api_server.py` en otra terminal?"
        ) from exc
    return r.json()


# ─── Paginación ──────────────────────────────────────────────────────────────

def fetch_paginated(
    endpoint: str,
    data_key: str,
    base_url: str = BASE_URL,
    page_size: int = PAGE_SIZE,
) -> list[dict]:
    """Recorre un endpoint paginado hasta agotar el campo `total`.

    Por qué paginar y no forzar `limit` al máximo
    ---------------------------------------------
    La API responde 30 registros por defecto (`limit: int = Query(default=30)`).
    Una llamada sin parámetros devuelve 30 de 200 órdenes SIN error ni
    advertencia: se pierde el 85% de los datos en silencio, y el pipeline
    seguiría produciendo una tabla con aspecto correcto.

    Se podría pedir `limit=300` y hoy funcionaría, pero eso ata el pipeline al
    volumen actual y vuelve a romperse —también en silencio— el día que los
    datos superen el tope del endpoint. Paginar cuesta cinco líneas más y no
    tiene ese modo de falla.

    La condición de corte es doble a propósito:
      - `not batch`     → la página vino vacía, no hay más que traer.
      - `skip >= total` → se alcanzó el total declarado por la API.
    Con una sola de las dos, un `total` mal informado por el servidor produciría
    un bucle infinito o una extracción incompleta.
    """
    items: list[dict] = []
    skip = 0
    total: int | None = None

    while True:
        r = requests.get(
            f"{base_url}/{endpoint}",
            params={"limit": page_size, "skip": skip},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        payload = r.json()

        batch = payload.get(data_key, [])
        total = payload.get("total", total)
        items.extend(batch)
        skip += page_size

        if not batch or (total is not None and skip >= total):
            break

    if total is not None and len(items) != total:
        raise RuntimeError(
            f"/{endpoint}: la API declara total={total} pero se extrajeron "
            f"{len(items)} registros. Extracción incompleta, no continúo."
        )

    return items


# ─── Orquestación ────────────────────────────────────────────────────────────

def extract_all(base_url: str = BASE_URL, save: bool = True) -> dict[str, list[dict]]:
    """Extrae los tres endpoints y opcionalmente persiste el snapshot crudo."""
    health = check_health(base_url)
    print(f"API OK · {health['records']}")

    raw = {
        "products": fetch_paginated("products", "products", base_url),
        "users": fetch_paginated("users", "users", base_url),
        "carts": fetch_paginated("carts", "carts", base_url),
    }

    for name, records in raw.items():
        declared = health["records"][name]
        estado = "OK" if len(records) == declared else "MISMATCH"
        print(f"  {name:<10} {len(records):>4} / {declared:<4} {estado}")

    if save:
        save_snapshot(raw)

    return raw


def save_snapshot(raw: dict[str, list[dict]], raw_dir: Path = RAW_DIR) -> None:
    """Guarda el crudo tal cual llegó, sin tocar una sola clave.

    Sirve para dos cosas: reejecutar el pipeline sin depender de que la API esté
    levantada, y tener una referencia inmutable contra la cual comprobar después
    cada decisión de limpieza.
    """
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, records in raw.items():
        (raw_dir / f"{name}.json").write_text(
            json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"Snapshot guardado en {raw_dir}")


def load_snapshot(raw_dir: Path = RAW_DIR) -> dict[str, list[dict]] | None:
    """Relee el snapshot si está completo; si falta alguno, devuelve None."""
    files = {n: raw_dir / f"{n}.json" for n in ("products", "users", "carts")}
    if not all(p.exists() for p in files.values()):
        return None
    return {n: json.loads(p.read_text(encoding="utf-8")) for n, p in files.items()}


def get_raw(refresh: bool = False, base_url: str = BASE_URL) -> dict[str, list[dict]]:
    """Punto de entrada del resto del pipeline: snapshot si existe, API si no."""
    if not refresh:
        snapshot = load_snapshot()
        if snapshot is not None:
            print(f"Snapshot reutilizado desde data/raw · "
                  f"{ {k: len(v) for k, v in snapshot.items()} }")
            return snapshot
    return extract_all(base_url)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extracción desde la API")
    parser.add_argument(
        "--refresh", action="store_true", help="Ignora el snapshot y vuelve a la API"
    )
    args = parser.parse_args()
    get_raw(refresh=args.refresh)
