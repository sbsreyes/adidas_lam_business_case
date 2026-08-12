"""
comparar_opciones.py — Evidencia empírica de por qué se eligió la Opción A.

No basta con argumentar que la Opción B tenía techo: se entrena y se enseña el
resultado. Este script ejecuta la Opción B completa (Linear Regression y Random
Forest sobre `revenue`) y mide la Opción A, para poder comparar con números.

Uso:
    python src/comparar_opciones.py

Genera:
    reports/comparacion_opciones.json   métricas para el deck
    reports/figures/13_opcion_b_diagnostico.png
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from sklearn.cluster import KMeans
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error, r2_score, silhouette_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

SEED = 42
ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "orders_enriched.db"
REPORTS = ROOT / "reports"
FIGS = REPORTS / "figures"


def cargar():
    with sqlite3.connect(DB) as conn:
        df = pd.read_sql("SELECT * FROM orders_enriched", conn)
    for c in ["is_realized", "is_cancelled"]:
        df[c] = df[c].astype(bool)
    return df, df[df["is_realized"]]


# ─── Opción B: predecir el revenue de una línea ──────────────────────────────

def opcion_b(real: pd.DataFrame) -> dict:
    """Entrena los dos modelos que pide el enunciado y mide de verdad.

    Features sugeridas por el enunciado: categoría, segmento de precio, país,
    % de descuento, rating del producto, tipo de retailer.
    """
    y = real["revenue"]
    X = pd.get_dummies(
        real[["category", "price_segment", "country", "retailer_type",
              "channel", "discount_pct", "rating"]],
        drop_first=True,
    ).fillna(real["rating"].median())

    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=SEED)

    modelos = {
        "Linear Regression": LinearRegression(),
        "Random Forest": RandomForestRegressor(
            n_estimators=300, random_state=SEED, n_jobs=-1
        ),
    }
    res = {}
    for nombre, m in modelos.items():
        m.fit(Xtr, ytr)
        pred = m.predict(Xte)
        res[nombre] = {
            "r2": float(r2_score(yte, pred)),
            "rmse": float(np.sqrt(mean_squared_error(yte, pred))),
            "rmse_pct_media": float(
                np.sqrt(mean_squared_error(yte, pred)) / yte.mean() * 100
            ),
        }

    rf = modelos["Random Forest"]
    imp = (pd.Series(rf.feature_importances_, index=X.columns)
             .sort_values(ascending=False))

    # Prueba decisiva: ¿se puede predecir `quantity`, la otra mitad del target?
    yq = real["quantity"]
    Xq_tr, Xq_te, yq_tr, yq_te = train_test_split(
        X, yq, test_size=0.25, random_state=SEED
    )
    rf_q = RandomForestRegressor(n_estimators=300, random_state=SEED, n_jobs=-1)
    rf_q.fit(Xq_tr, yq_tr)
    r2_quantity = float(r2_score(yq_te, rf_q.predict(Xq_te)))

    # Y el precio unitario, la mitad que sí es predecible
    yp = real["unit_price"]
    Xp_tr, Xp_te, yp_tr, yp_te = train_test_split(
        X, yp, test_size=0.25, random_state=SEED
    )
    rf_p = RandomForestRegressor(n_estimators=300, random_state=SEED, n_jobs=-1)
    rf_p.fit(Xp_tr, yp_tr)
    r2_precio = float(r2_score(yp_te, rf_p.predict(Xp_te)))

    baseline = float(np.sqrt(mean_squared_error(yte, np.full(len(yte), ytr.mean()))))

    return {
        "modelos": res,
        "importancia_top8": imp.head(8).round(4).to_dict(),
        "r2_prediciendo_quantity": r2_quantity,
        "r2_prediciendo_unit_price": r2_precio,
        "rmse_baseline_media": baseline,
        "revenue_medio_test": float(yte.mean()),
        "n_train": len(Xtr),
        "n_test": len(Xte),
        "corr_quantity": real[["quantity", "unit_price", "discount_pct",
                               "rating", "stock"]].corr()["quantity"]
                             .drop("quantity").round(4).to_dict(),
        "_pred_rf": modelos["Random Forest"].predict(Xte),
        "_yte": yte.values,
        "_imp": imp,
    }


# ─── Opción A: segmentación ──────────────────────────────────────────────────

def opcion_a(df: pd.DataFrame, real: pd.DataFrame) -> dict:
    g = real.groupby("user_id")
    f = pd.DataFrame({
        "n_ordenes": g["order_id"].nunique(),
        "revenue_total": g["revenue"].sum(),
        "ticket_medio": g["revenue"].sum() / g["order_id"].nunique(),
        "n_categorias": g["category"].nunique(),
        "precio_medio": g["unit_price"].mean(),
        "pct_premium": g.apply(
            lambda x: (x["price_segment"] == "Premium").mean() * 100,
            include_groups=False),
    })
    tot = df.groupby("user_id")["revenue"].sum()
    canc = df[df["is_cancelled"]].groupby("user_id")["revenue"].sum()
    f["tasa_cancelacion"] = canc.reindex(f.index).fillna(0) / tot.reindex(f.index) * 100

    X = StandardScaler().fit_transform(f)
    km = KMeans(n_clusters=3, random_state=SEED, n_init=10).fit(X)
    f["cluster"] = km.labels_

    perfil = f.groupby("cluster").agg(
        retailers=("n_ordenes", "size"),
        revenue=("revenue_total", "sum"),
        pct_premium=("pct_premium", "mean"),
        cancelacion=("tasa_cancelacion", "mean"),
    )
    perfil["pct_revenue"] = (perfil["revenue"] / perfil["revenue"].sum() * 100)

    return {
        "silhouette": float(silhouette_score(X, km.labels_)),
        "n_retailers": int(len(f)),
        "rango_revenue": [float(f["revenue_total"].min()),
                          float(f["revenue_total"].max())],
        "perfil": perfil.round(2).to_dict("index"),
    }


# ─── Gráfico diagnóstico ─────────────────────────────────────────────────────

def grafico(b: dict) -> None:
    sns.set_theme(style="whitegrid")
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.6))

    yte, pred = b["_yte"], b["_pred_rf"]
    axes[0].scatter(yte, pred, s=22, alpha=0.5, color="#c0392b")
    lim = [0, max(yte.max(), pred.max()) * 1.05]
    axes[0].plot(lim, lim, ls="--", color="#2c3e50", lw=1.4, label="Predicción perfecta")
    axes[0].set_title(f"Opción B · Random Forest\nR² = {b['modelos']['Random Forest']['r2']:.3f}")
    axes[0].set_xlabel("Revenue real (USD)")
    axes[0].set_ylabel("Revenue predicho (USD)")
    axes[0].legend(fontsize=8)

    imp = b["_imp"].head(8)[::-1]
    axes[1].barh(imp.index, imp.values, color="#3d7ea6")
    axes[1].set_title("Importancia de variables (RF)")
    axes[1].set_xlabel("Importancia")
    axes[1].tick_params(axis="y", labelsize=8)

    comp = pd.Series({
        "Predecir\nunit_price": b["r2_prediciendo_unit_price"],
        "Predecir\nrevenue": b["modelos"]["Random Forest"]["r2"],
        "Predecir\nquantity": b["r2_prediciendo_quantity"],
    })
    colores = ["#27ae60" if v > 0.3 else "#c0392b" for v in comp.values]
    bars = axes[2].bar(comp.index, comp.values, color=colores, width=0.55)
    axes[2].bar_label(bars, fmt="%.3f", fontsize=10, fontweight="bold")
    axes[2].axhline(0, color="#2c3e50", lw=1)
    axes[2].set_title("El techo de la Opción B, desglosado")
    axes[2].set_ylabel("R² en test")

    plt.tight_layout()
    FIGS.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGS / "13_opcion_b_diagnostico.png", dpi=150, bbox_inches="tight")
    print("→ reports/figures/13_opcion_b_diagnostico.png")


if __name__ == "__main__":
    df, real = cargar()
    print(f"{len(real)} líneas realizadas · {real['user_id'].nunique()} retailers\n")

    b = opcion_b(real)
    a = opcion_a(df, real)
    grafico(b)

    print("─── OPCIÓN B (regresión) ───")
    for m, v in b["modelos"].items():
        print(f"  {m:<20} R²={v['r2']:+.3f}  RMSE=${v['rmse']:,.0f} "
              f"({v['rmse_pct_media']:.0f}% del revenue medio)")
    print(f"  RMSE de predecir siempre la media: ${b['rmse_baseline_media']:,.0f}")
    print(f"\n  R² prediciendo unit_price : {b['r2_prediciendo_unit_price']:+.3f}")
    print(f"  R² prediciendo quantity   : {b['r2_prediciendo_quantity']:+.3f}")
    print("\n  Top variables (RF):")
    for k, v in list(b["importancia_top8"].items())[:5]:
        print(f"    {k:<34} {v:.3f}")

    print("\n─── OPCIÓN A (segmentación) ───")
    print(f"  Silhouette k=3: {a['silhouette']:.3f} · n={a['n_retailers']}")
    print(f"  Rango de revenue por retailer: "
          f"${a['rango_revenue'][0]:,.0f} — ${a['rango_revenue'][1]:,.0f}")
    for c, v in a["perfil"].items():
        print(f"    cluster {c}: {int(v['retailers']):>2} retailers · "
              f"{v['pct_revenue']:>5.1f}% revenue · "
              f"{v['pct_premium']:>5.1f}% Premium · "
              f"{v['cancelacion']:>5.1f}% cancelación")

    salida = {k: v for k, v in b.items() if not k.startswith("_")}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "comparacion_opciones.json").write_text(
        json.dumps({"opcion_b": salida, "opcion_a": a}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print("\n→ reports/comparacion_opciones.json")
