# SportRetail LAM — Technical Assessment · Data Scientist

Solución end-to-end para el caso de negocio de SportRetail LAM: pipeline ETL sobre una API REST, dashboard exploratorio y modelo de segmentación de clientes.

**Autor:** Santiago Alvarán · **Python:** 3.12.10

---

## Resultados en una página

| | |
|---|---|
| **Tabla maestra** | `orders_enriched` — 721 líneas × 35 columnas · 18/18 validaciones OK |
| **Revenue realizado** | $3,640,407 USD |
| **Revenue cancelado** | $533,851 USD (12.8%) |
| **Retailers** | 100 registrados · 85 con alguna orden · 82 con revenue realizado |
| **Parte 3** | Opción A — Segmentación de clientes (K-Means, k=3) |

**Los tres hallazgos principales:**

1. **El 31% del revenue proviene del segmento Premium, que existe únicamente en Footwear.** Ninguna otra categoría tiene un solo producto por encima de $200 — el máximo es $130 en Apparel, $110 en Equipment y $87 en Accessories. Es a la vez un riesgo de concentración y la oportunidad de surtido más evidente.
2. **Se cancela el 12.8% del valor generado, y no al azar:** Chile cancela 18.2% y Perú 17.9%, contra 5.0% de México. Una brecha de 3.6× entre mercados con el mismo catálogo y los mismos canales sugiere causa operativa replicable, no condición de mercado.
3. **11 retailers con apetito Premium ven cancelado el 30.4% de lo que intentan comprar** —2.4 veces la media global— un hallazgo que no aparece en ningún gráfico agregado y solo emergió al segmentar.

---

## Reproducción

### Requisitos

- Python **3.12** (probado en 3.12.10)
- Git

> El proyecto se desarrolló con Python 3.12 deliberadamente. Python 3.13/3.14 aún no tiene ruedas precompiladas estables para todo el stack científico y `pip` intentaría compilar desde fuente.

### Instalación

```bash
git clone https://github.com/sbsreyes/adidas_lam_business_case.git
cd adidas_lam_business_case
```

**Windows (PowerShell):**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Si PowerShell bloquea la activación con un error de *execution policy*:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**macOS / Linux:**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 1. Levantar la API

En una terminal dedicada (queda ocupada):

```bash
python api/api_server.py
```

Verificar en otra terminal:

```bash
curl http://localhost:8000/health
# {"status":"ok","records":{"products":120,"users":100,"carts":200}}
```

Documentación interactiva: <http://localhost:8000/docs>

> **No ejecutar `generate_data.py`.** Los JSON provistos ya están en `api/`; regenerarlos produciría datos aleatorios distintos y ninguna cifra de este README sería reproducible.

### 2. Ejecutar el ETL

```bash
python src/pipeline.py            # usa el snapshot de data/raw si existe
python src/pipeline.py --refresh  # fuerza nueva extracción desde la API
```

Genera en `data/processed/`: `orders_enriched.db`, `.parquet`, `.csv` y `staging.db`.

Cada módulo se ejecuta también de forma independiente (`python src/staging.py`, `python src/profiling.py`, …).

### 3. Ejecutar los notebooks

En orden: `01_etl` → `02_visualization` → `03_model`.

Desde VS Code o Jupyter, seleccionando el kernel del `.venv`. Si el entorno no aparece en la lista de kernels:

```bash
python -m ipykernel install --user --name adidas_lam --display-name "Python (.venv adidas)"
```

O sin abrir la interfaz, ejecutándolos en bloque:

```bash
jupyter nbconvert --to notebook --execute --inplace notebooks/01_etl.ipynb
jupyter nbconvert --to notebook --execute --inplace notebooks/02_visualization.ipynb
jupyter nbconvert --to notebook --execute --inplace notebooks/03_model.ipynb
```

> El notebook `01_etl` requiere la API corriendo. Los otros dos leen de `data/processed/` y no la necesitan.

---

## Estructura

```
adidas_lam_business_case/
├── api/                            Servidor mock provisto por la prueba
│   ├── api_server.py
│   ├── generate_data.py
│   └── products.json · users.json · carts.json
├── src/                            Pipeline ETL modular y reutilizable
│   ├── etl.py                      Extracción paginada desde la API
│   ├── staging.py                  Volcado crudo a SQLite, sin limpiar
│   ├── profiling.py                Auditoría de calidad previa a transformar
│   ├── transform.py                Limpieza, revenue, segmentación, enriquecimiento
│   └── pipeline.py                 Orquestación, validación y persistencia
├── notebooks/
│   ├── 01_etl.ipynb                Parte 1 — ETL documentado
│   ├── 02_visualization.ipynb      Parte 2 — Dashboard (7 gráficos)
│   └── 03_model.ipynb              Parte 3 — Segmentación de clientes
├── data/
│   ├── raw/                        Snapshots JSON (ignorados por git)
│   └── processed/                  orders_enriched.{db,parquet,csv} · staging.db
│                                   customer_segments.csv
├── reports/figures/                PNG generados por los notebooks
├── requirements.txt
└── README.md
```

### Arquitectura del ETL

```
API REST  ──▶  extract  ──▶  staging  ──▶  transform  ──▶  validate  ──▶  load
               etl.py       staging.py    transform.py   pipeline.py   pipeline.py
                              │                                            │
                          staging.db                            orders_enriched.db
                        (crudo, sin limpiar)                     (.parquet, .csv)
```

La lógica vive en módulos importables; los notebooks los invocan y documentan las decisiones.

**Por qué existe la capa de staging:** guardar el crudo antes de tocarlo deja una línea base inmutable contra la cual verificar cada decisión de limpieza. Permite afirmar *"antes había 12 `quantity` nulos, después 0, y esto fue lo que se hizo"* en vez de pedir que se confíe en el resultado.

---

## Decisiones técnicas

### Extracción

La API limita a **30 registros por defecto** (`limit: int = Query(default=30, ge=1, le=200)`). Una llamada sin parámetros devuelve 30 de 200 órdenes sin error ni advertencia.

Se implementó paginación con `skip` comparando contra el campo `total`, en lugar de forzar `limit=300`. Forzar el límite funciona con el volumen actual pero se rompe en silencio si crece por encima del tope del endpoint. La condición de corte es doble (`not batch or skip >= total`) para evitar un bucle infinito si `total` viniera mal informado, y una verificación final aborta si lo extraído no coincide con lo declarado.

### Auditoría de calidad

Ejecutada **antes** de limpiar. Auditar después solo demostraría que la limpieza corrió, no que hiciera falta.

| Hallazgo | Cantidad | Decisión |
|---|---:|---|
| `quantity` nulo | 12 (1.64%) | **Excluir esas líneas** |
| `stock` nulo | 2 | Dejar como `NaN` |
| `rating` nulo | 4 | Dejar como `NaN` |
| `email` nulo | 3 | Dejar como `NaN` |
| Duplicados | **0** | Verificado por 4 criterios, no asumido |
| Líneas huérfanas | 0 | `LEFT JOIN` de todos modos |
| Valores imposibles | 0 | Regla escrita igualmente |

**Sobre los 12 `quantity` nulos.** Se excluyen porque sin cantidad no existe revenue: la fila no aporta a ninguna métrica. Están dispersos en 11 órdenes, 3 categorías, los 3 canales y 4 estados —patrón MCAR— así que descartarlos no sesga ningún segmento, y cada orden afectada conserva otras líneas válidas: las 200 órdenes sobreviven. Imputar con la mediana (64 uds.) habría inventado ~$66k de ventas inexistentes: **en una métrica financiera, fabricar revenue es peor que perder el 1.6% de las filas.**

**Sobre los duplicados.** El README de la API afirma *"~3 productos duplicados en el catálogo"*. Se verificó por `id`, por `sku` y por `(title, brand, price)`: **no existen**. `generate_data.py` los añade y acto seguido los descarta con `products[:n]`. Se documenta para dejar claro que su ausencia fue comprobada, no pasada por alto.

**Sobre las 27 órdenes canceladas.** Se conservan en la tabla maestra con la bandera `is_realized`, en vez de filtrarlas en el ETL. Representan $533,851 y su análisis resultó ser uno de los hallazgos principales; excluirlas habría eliminado la pregunta antes de poder formularla.

### Transformaciones

- **`revenue = unit_price × quantity`**, usando el precio registrado en la orden y no el de catálogo. Se añaden `discount_amount` y `revenue_net` como columnas adicionales.
- **Segmento de precio** sobre el precio unitario de la transacción. El enunciado no define a qué tramo pertenecen exactamente $50 y $200: **se asignan a `Mid`** (intervalo cerrado) y queda documentado. Implementado con máscaras explícitas en vez de `pd.cut`, que esconde el criterio de los bordes en un parámetro.
- **Enriquecimiento con `LEFT JOIN`** por `user_id` y `product_id`, con `validate="many_to_one"`. Si el catálogo tuviera un `product_id` repetido, el join duplicaría filas e inflaría el revenue en silencio; con ese parámetro pandas lanza excepción. Un `INNER JOIN` habría borrado ventas sin dejar rastro.
- **Normalización de texto:** solo `strip()`. Los países vienen como `México` y `Perú` de forma consistente; aplicar `title()` o quitar tildes solo introduciría discrepancias con el origen.

### Validación

18 pruebas automáticas antes de persistir. Las bloqueantes detienen el pipeline con `sys.exit(1)`: es preferible fallar ruidosamente a escribir una tabla corrupta que alimentaría los gráficos y el modelo.

La prueba central recalcula `revenue` desde cero y lo compara con el valor persistido, lo que detecta corrupción por joins mal hechos o reasignaciones accidentales — errores que no se ven mirando la tabla.

### Dashboard (Parte 2)

Siete gráficos con insight de negocio escrito debajo de cada uno. Dos merecen mención:

- **Gráfico 1** combina volumen absoluto por país con revenue por retailer activo. La segunda vista corrige la primera: Chile es último en facturación pero tercero por retailer, porque tiene la cartera más pequeña (14 cuentas). El revenue por retailer se mueve en una banda estrecha ($38k–$52k) mientras el volumen total varía un 66% — **la diferencia entre mercados es de cobertura, no de calidad de la demanda**.
- **Gráfico 1b** cruza canal × país por ingreso unitario. Los marginales son planos; la variación entre celdas la explica el mix Premium (r = 0.65). No es un mapa de poder de negociación —`price_vs_catalog_pct = 0` en las 721 líneas— sino de penetración de Footwear Premium.

### Modelo (Parte 3 — Opción A)

**Por qué la Opción A.** Se midió antes de elegir. En la Opción B, `revenue = unit_price × quantity` y `quantity` **no correlaciona con ninguna variable disponible** (máx. 0.065 con `discount_pct`). Solo el precio es predecible, lo que produciría un modelo con R² aceptable e importancia de variables trivial: parece funcionar y no explica nada. La Opción A tiene estructura real — el revenue por retailer va de $425 a $166,591.

**Algoritmo:** K-Means (k=3, `random_state=42`), validado contra clustering jerárquico Ward.

**Features:** solo comportamiento de compra (frecuencia, revenue, ticket, amplitud de surtido, precio medio, % Premium, tasa de cancelación). `country` y `retailer_type` quedan **fuera del modelo** —son demografía, no comportamiento— y se usan después para perfilar. Si se incluyeran, los clusters replicarían la geografía; al dejarlos fuera, cualquier patrón geográfico emergente es un hallazgo y no una tautología.

**Selección de k:** silhouette y codo convergen en 3 (0.337, frente a 0.276 en k=4). Davies-Bouldin sugiere 6, y esa señal se descarta con argumento: DB premia grupos compactos y de tamaño parejo, y **en su óptimo el cluster más pequeño tiene 2 clientes**. Dos retailers no son un segmento. Validado contra Ward: **95.1% de concordancia** y silhouette prácticamente idéntico (0.337 vs 0.321).

| Segmento | Retailers | % Revenue | Perfil | Acción |
|---|---:|---:|---|---|
| **Cuentas núcleo** | 35 | 70.6% | 3.2 órdenes, 3.8 categorías, cancela 6.8% | Fidelización con rappel anual |
| **Premium ocasionales** | 11 | 11.3% | 27.4% líneas Premium · **cancela 30.4%** | Auditar cancelaciones, luego reactivar |
| **Volumen económico** | 36 | 18.1% | $69 precio medio, 0.9% Premium | Automatizar y ampliar surtido |

**Patrón emergente en las variables excluidas:** los Premium ocasionales se concentran en Colombia y Perú (36.4% cada uno), **no hay ninguno en México** —el país con menor cancelación— y **ninguno es retailer `Independent`**. Refuerza la hipótesis operativa: no son clientes pequeños que se arrepienten, son cuentas con capacidad de compra cuyos pedidos de gama alta no se completan.

---

## Limitaciones

Estas advertencias son parte del resultado, no una nota al pie:

- **Sin costos ni márgenes.** Todo el análisis es de *ingreso*, no de *rentabilidad*. No puede descartarse que las cuentas núcleo sean las menos rentables.
- **Un solo año (2024).** Los picos de agosto y noviembre son consistentes con estacionalidad conocida del sector, pero con una observación por mes no se distingue patrón de fluctuación.
- **Sin motivo ni fecha de cancelación.** Se mide *cuánto* y *dónde* se cancela, no *por qué*.
- **`quantity` es ruido.** Verificado: no correlaciona con ninguna variable. Los datos sintéticos no modelan comportamiento realista de tamaño de pedido.
- **`price_vs_catalog_pct = 0` en las 721 líneas.** No hay negociación de precios, algo central en wholesale real. Imposibilita cualquier análisis de elasticidad.
- **Solo 4 de 5 categorías.** `Team Sports` está definida en el generador pero nunca llega a los datos: el bucle corta en 120 productos (4 × 30).
- **n=82 para la segmentación**, con silhouette de 0.337. Los segmentos sirven para diseñar políticas comerciales, **no para decidir sobre un cliente individual**. El segmento menor tiene 11 clientes y sus estadísticos son frágiles.

**Datos que mejorarían los resultados**, por impacto esperado: márgenes por producto, historial multianual, motivo de cancelación, datos firmográficos del retailer (para calcular cuota de bolsillo), costo de servir por cliente, e historial de interacciones comerciales.

---

## Supuestos declarados

| Supuesto | Motivo |
|---|---|
| Los precios están en **USD** | El documento usa `$` pero opera en 5 países con 5 monedas. Razonable en wholesale regional, pero no está declarado en el origen. |
| Las órdenes `cancelled` **no** cuentan como revenue realizado | 27 de 200 órdenes. Incluirlas inflaría las ventas un 12.8%. |
| `revenue` se calcula **bruto**, sin descuento | El enunciado lo define literalmente como `unit_price × quantity`. El neto se ofrece aparte. |
| Un `cart` equivale a una **orden de compra** de un retailer | La API los llama "carts" por herencia de DummyJSON; aquí son órdenes wholesale. |
| `delivered`, `shipped` y `confirmed` son revenue realizado | Solo `cancelled` se considera no realizado. |
| Los bordes $50 y $200 pertenecen a **Mid** | El enunciado no lo define. Criterio explícito y auditable. |

---

## Entregables

| Archivo | Descripción |
|---|---|
| `src/*.py` | Pipeline ETL modular (5 módulos) |
| `notebooks/01_etl.ipynb` | Parte 1 — ETL con decisiones documentadas |
| `notebooks/02_visualization.ipynb` | Parte 2 — 7 gráficos con insights de negocio |
| `notebooks/03_model.ipynb` | Parte 3 — Segmentación (EDA, modelo, conclusiones) |
| `data/processed/orders_enriched.{db,parquet,csv}` | Tabla maestra persistida |
| `data/processed/customer_segments.csv` | Asignación de segmento por retailer |
| `requirements.txt` | Dependencias con versiones fijadas |
