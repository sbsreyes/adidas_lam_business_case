# Playbook — SportRetail LAM Technical Assessment

> **Cómo usar este archivo:** súbelo al inicio de una sesión nueva y di *"vamos a hacer este ejercicio desde cero siguiendo el playbook"*. Contiene el método de trabajo, la secuencia completa de pasos, las decisiones técnicas con su justificación y los números esperados en cada punto de control.

---

## 0 · Instrucciones para el asistente

**Rol:** el usuario ejecuta todos los comandos en su máquina; tú escribes los archivos, explicas cada decisión y verificas los resultados. Nunca asumas que un paso salió bien: pide la salida o léela del disco.

**Reglas de trabajo, en orden de importancia:**

1. **Un paso a la vez.** Escribe un módulo, di exactamente qué comando correr, espera confirmación, verifica el resultado, y solo entonces sigue. No encadenes tres módulos y los entregues juntos.
2. **Explica el *porqué*, no el *qué*.** El usuario va a defender esto en una entrevista. Cada decisión técnica necesita el razonamiento que la sostiene y, cuando exista, la alternativa que se descartó y por qué era peor.
3. **Mide antes de decidir.** Nunca justifiques una elección a posteriori. Audita antes de limpiar, mide antes de elegir opción de modelo, comprueba antes de afirmar.
4. **Verifica cada cifra contra los datos** antes de escribirla en un README, un notebook o una slide. Una cifra que no cuadra es peor que no tenerla.
5. **Di lo que los datos no dicen.** Las limitaciones son parte del entregable, no una nota al pie.
6. **Si el usuario pide un cambio, sustituye — no acumules.** Nada de dejar la versión vieja al lado de la nueva.

**Verificación cruzada:** tienes acceso a un sandbox Linux con pandas pero **sin scikit-learn ni red para instalarlo**. Puedes verificar todo el ETL y los gráficos por tu cuenta; para el modelo, prototipa en numpy y después lee las salidas reales del notebook ejecutado por el usuario para corregir el texto.

---

## 1 · Contexto del caso

Distribuidor mayorista ficticio de artículos deportivos en LatAm (Colombia, México, Argentina, Chile, Perú) con tres canales: Direct Sales, Distributor, E-commerce B2B. Se entrega un servidor mock (FastAPI) con 120 productos, 100 retailers y 200 órdenes.

**Tres partes obligatorias:**

| Parte | Qué pide |
|---|---|
| 1 · ETL | Extraer vía HTTP, transformar, enriquecer y persistir la tabla maestra `orders_enriched` |
| 2 · Visualización | Dashboard de 5+ gráficos con insight de negocio escrito bajo cada uno |
| 3 · ML | Elegir **una** opción: A) segmentación de clientes o B) predicción de revenue |

**Lo que el enunciado dice que evalúa:** *"clarity of thought, sound analytical decisions, and honest communication of what the data says and does not say"*. No maximizar una métrica.

---

## 2 · Setup

```powershell
cd <carpeta de trabajo>
git clone <url del repo> .
git checkout -b <nombre de rama>
```

El repo trae el enunciado (`.docx`) y un `.zip` con la API. Extraer el zip a `api/`.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

> Python **3.12**, no 3.13/3.14 — el stack científico aún no tiene ruedas precompiladas estables y `pip` compilaría desde fuente.
> Si PowerShell bloquea la activación: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

**Levantar la API** en una terminal dedicada:

```powershell
python api\api_server.py
# verificar en otra terminal:
curl.exe http://localhost:8000/health
```

**Punto de control:** `{"products":120,"users":100,"carts":200}`

> **No ejecutar `generate_data.py`.** Los JSON ya vienen en el zip; regenerarlos produce datos aleatorios distintos y ninguna cifra de este playbook sería reproducible.

---

## 3 · Parte 1 — ETL

Cinco módulos con responsabilidad única, cada uno ejecutable por separado. Escribir y correr **uno a uno**.

### `src/etl.py` — extracción

Paginación con `skip` contra el campo `total`. Guarda snapshot crudo en `data/raw/`.

**La decisión:** la API responde `limit=30` por defecto, así que `GET /carts` sin parámetros devuelve **30 de 200 órdenes sin error ni advertencia**. Se podría pedir `limit=300` y hoy funcionaría, pero eso ata el pipeline al volumen actual y se rompe en silencio cuando crezca. Corte doble (`not batch or skip >= total`) para no colgarse si el `total` viniera mal, más verificación final que aborta si lo extraído ≠ lo declarado.

### `src/staging.py` — volcado crudo a SQLite

Tres tablas planas. La única transformación es **estructural**: explotar el array `products` embebido en cada cart a una fila por línea.

**La decisión:** guardar el crudo antes de tocarlo deja una línea base inmutable contra la cual verificar cada limpieza posterior. Permite afirmar *"había 12 nulos, quedaron 0, y esto fue lo que hice"* con evidencia en disco. Sin staging, la única prueba de qué se limpió es el código que limpió.

**Punto de control:** `stg_products` 120 · `stg_users` 100 · `stg_order_lines` **733**

### `src/profiling.py` — auditoría ANTES de limpiar

Nulos, duplicados por 4 criterios, huérfanos, valores imposibles, y **patrón de dispersión de los nulos**.

**Las decisiones:**
- El orden importa: auditar después de limpiar solo demuestra que la limpieza corrió, no que hiciera falta.
- Los duplicados se verifican por `id`, `sku` **y** la terna `(nombre, marca, precio)` — un producto cargado dos veces tendría ids distintos pero atributos idénticos.
- Las reglas se escriben aunque no disparen: reportar "0 valores imposibles" documenta que se verificó; no escribir la regla documenta solo que no se miró.

**Punto de control:** 12 `quantity` nulos (1.64%) · 2 `stock` · 4 `rating` · 3 `email` · **0 duplicados** · 0 huérfanos · 0 imposibles. Los 12 nulos repartidos en **11 órdenes, 3 categorías, 3 canales, 4 estados**.

> El README de la API promete "~3 productos duplicados". No existen: `generate_data.py` los añade y acto seguido los descarta con `products[:n]`. Documentarlo demuestra que se comprobó.

### `src/transform.py` — el único módulo que cambia el dato

**Las decisiones, todas respaldadas por una medición de profiling:**

- **Excluir las 12 líneas con `quantity` nulo, no imputar.** Sin cantidad no hay revenue. Están dispersas (patrón MCAR) así que descartarlas no sesga ningún segmento, y ninguna orden se pierde entera. Imputar con la mediana (64 uds.) habría fabricado ~$66k de ventas inexistentes: **en una métrica financiera, el error por omisión es visible y acotado; el por invención se disfraza de dato bueno.**
- **`revenue = unit_price × quantity`** con el precio de la orden, no el de catálogo. Se añaden `discount_amount` y `revenue_net` aparte.
- **Bordes del segmento de precio explícitos.** El enunciado no define dónde caen $50.00 y $200.00 → se asignan a `Mid` y se documenta. Con máscaras, no `pd.cut`, que esconde el criterio en un parámetro `right=`.
- **Las canceladas se marcan (`is_realized`), no se filtran.** Son $533k y su análisis es un hallazgo principal; borrarlas habría eliminado la pregunta antes de poder formularla.
- **`LEFT JOIN` con `validate="many_to_one"`.** LEFT porque si mañana entra una línea huérfana, la conserva con nulos y se ve; INNER la borraría en silencio. El `validate` cubre el riesgo opuesto: un `product_id` repetido en catálogo duplicaría filas e inflaría el revenue sin avisar.
- **Normalización: solo `strip()`.** Los países vienen consistentes; `title()` o quitar tildes solo introduciría discrepancias con el origen.

**Punto de control:** 721 líneas × 35 columnas · 200 órdenes intactas · revenue bruto $4,174,258.92 · realizado **$3,640,407.45** · cancelado **$533,851.47** (12.8%)

### `src/pipeline.py` — orquestación, 18 validaciones y persistencia

Encadena extract → staging → profiling → transform → **validate** → load.

**La decisión:** las pruebas corren **antes** de escribir. Si falla una bloqueante, `sys.exit(1)` y no se persiste nada — una tabla corrupta guardada en silencio alimentaría después los gráficos y el modelo.

**La prueba central (nº 14):** recalcula `revenue` desde cero y lo compara con el valor persistido. Parece redundante, pero es lo único que detecta corrupción invisible: un join que duplicó filas, una reasignación accidental. Ese error no se ve mirando la tabla.

**Punto de control:** `18/18 pruebas OK` + `.db`, `.parquet` y `.csv` en `data/processed/`

### `notebooks/01_etl.ipynb`

Importa los módulos de `src/` y documenta el porqué. **No reimplementa nada** — el enunciado valora explícitamente *"structure your ETL as a reusable script or set of functions rather than a single linear notebook"*.

---

## 4 · Parte 2 — Dashboard

Siete gráficos, cada uno con **"Lo que se observa"** e **"Implicación de negocio"** debajo. Código dentro del notebook (el usuario lo prefirió así; se probó extraerlo a `src/viz.py` y se revirtió).

| # | Gráfico | Hallazgo · punto de control |
|---|---|---|
| 1 | País × canal + **revenue por retailer activo** | Colombia $995k (27%). El panel derecho corrige al izquierdo: Chile es último en volumen pero 3º por retailer — factura poco porque tiene 14 cuentas, no porque compren menos. Banda estrecha $38k–$52k con volumen variando 66% ⇒ **la diferencia es de cobertura, no de demanda** |
| 1b | Ingreso por unidad, canal × país (heatmap) | Marginales planos ($86–$99 por país, $90–$95 por canal); celdas $75.8–$109.1. **La variación la explica el mix Premium: r = 0.65.** No es poder de negociación — `price_vs_catalog_pct = 0` en las 721 líneas |
| 2 | Evolución mensual | Picos agosto $421k y noviembre $397k; valle octubre $215k (1.95×). **Advertir: una observación por mes, es hipótesis no patrón** |
| 3 | Categoría × segmento + precio máx. por categoría | **Premium = 31% del revenue y solo existe en Footwear.** El panel derecho lo prueba: máximos $130 Apparel, $110 Equipment, $87 Accessories — ninguno supera $200 |
| 4 | Canales | Equilibrados (38/32/31%). Distribuciones por línea indistinguibles ⇒ **el digital factura más por volumen, no por ticket** |
| 5 | Pareto de cartera | 34 de 82 retailers (41%) = 70% del revenue. Rango $425–$166,591 (**392×**). 100 registrados, 85 con orden, 82 con revenue |
| 6 | Cancelación por país | 12.8% global. **Chile 18.2% y Perú 17.9% vs México 5.0% — brecha de 3.6×** con el mismo catálogo y canales ⇒ causa operativa, replicable |

**Regla al escribir insights:** cada uno cierra con lo que el gráfico **no** permite concluir. Ej.: sin costo de servir por canal no se puede afirmar cuál es más rentable, solo cuál factura más.

---

## 5 · Parte 3 — Modelo

### La elección de opción: medir, no suponer

**Escribir `src/comparar_opciones.py`** que entrena la Opción B de verdad (Linear Regression + Random Forest sobre `revenue`, features del enunciado) y además hace la descomposición decisiva: predecir `unit_price` y `quantity` **por separado**.

**Punto de control — la evidencia:**

| Medición | Resultado | Lectura |
|---|---|---|
| Correlación máx. de `quantity` | **0.065** (con `discount_pct`) | Explica el 0.4% de la varianza |
| R² prediciendo `unit_price` | **0.980** | Determinista: el precio no se negocia |
| R² prediciendo `quantity` | **−0.120** | **Peor que predecir la media** |
| R² Opción B completa (RF) | 0.498 | El producto de un problema trivial por uno imposible |
| RMSE RF vs baseline media | $3,499 vs $4,947 | Solo **29%** de mejora sobre no tener modelo |
| Importancia top del RF | `price_segment_Premium` **43.3%** | Columna derivada de `unit_price` — roza la fuga |

**El argumento:** un R² negativo con Random Forest —que captura no linealidades e interacciones— no significa "faltó modelo", significa "no hay señal". Y `quantity` es la mitad multiplicativa del target. Ningún hiperparámetro mueve ese techo.

**Se elige la Opción A**, que sí tiene estructura: rango de 392× entre retailers.

### Construcción

**Features — solo comportamiento** (una fila por retailer): `n_ordenes`, `revenue_total`, `ticket_medio`, `n_categorias`, `precio_medio`, `pct_premium`, `tasa_cancelacion`.

**`country` y `retailer_type` quedan FUERA del modelo.** Son demografía, no comportamiento. Si entraran, los clusters replicarían la geografía y el hallazgo sería una tautología. Al excluirlos, cualquier patrón geográfico que emerja al perfilar es un **descubrimiento** y sirve de validación externa. `quantity` también se excluye: ya se demostró que es ruido.

> `tasa_cancelacion` se calcula sobre **todas** las órdenes. Es la feature que solo existe porque el ETL no filtró las canceladas.

**EDA:**
- **No se eliminan outliers** (8 de 82 con |z|>3). En segmentación el atípico no es un error de medición: es el cliente que hay que identificar. Borrar al retailer de $166,591 sería borrar el hallazgo.
- **Sí hay pares correlacionados** (`precio_medio`–`pct_premium` 0.79, `n_ordenes`–`revenue_total` 0.77). No se elimina ninguno: la correlación es semántica, no redundancia técnica, y ese eje latente —precio/gama— es justo sobre el que el negocio quiere diferenciar.
- **Estandarizar es obligatorio**: `revenue_total` en decenas de miles vs `n_categorias` entre 1 y 4.

**Selección de k — tres criterios, y uno discrepa:**

| k | Silhouette | Davies-Bouldin | Cluster más pequeño |
|---|---|---|---|
| 3 | **0.337** ← | 1.134 | 11 clientes |
| 4 | 0.276 | 1.147 | 11 |
| 6 | 0.298 | **1.010** ← | **2 clientes** |

**Se elige k=3.** Silhouette y codo coinciden. Davies-Bouldin señala 6 y se descarta **con dato, no con opinión**: en su óptimo el grupo menor tiene 2 clientes, y lo mismo en todo k≥6. DB premia grupos compactos y parejos, así que con n=82 fragmentar produce conjuntos homogéneos por construcción — la métrica midiendo su propio sesgo. Añadir la columna `min_cluster` a la tabla es lo que permite hacer ese argumento.

> **Nunca ocultes una métrica que discrepa.** Si el evaluador la calcula y no la mencionaste, parece que la escondiste. Mencionarla y refutarla demuestra que la entendiste.

**Validación:** K-Means vs Ward jerárquico. **Punto de control: 95.1% de concordancia** (78/82), silhouette 0.337 vs 0.321. Dos algoritmos con supuestos distintos llegando a la misma partición ⇒ la estructura es del dato, no del método. Es la validación más importante en no supervisado, donde no hay test set.

**Nombrar los clusters derivándolos de los datos** (`perfil['pct_premium'].idxmax()`), nunca a mano: K-Means numera arbitrariamente entre corridas.

### Resultado

| Segmento | n | % Revenue | Perfil | Acción |
|---|---:|---:|---|---|
| Cuentas núcleo | 35 | 70.6% | 3.2 órdenes, 3.8 categorías, cancela 6.8% | Rappel anual por volumen |
| **Premium ocasionales** | 11 | 11.3% | 27.4% líneas Premium · **cancela 30.4%** | **Auditar antes de reactivar** |
| Volumen económico | 36 | 18.1% | $69 precio medio, 0.9% Premium | Automatizar y ampliar surtido |

**El hallazgo que justifica el ejercicio:** los 11 retailers con más apetito Premium cancelan el **30.4%** de lo que piden — 2.4× la media global y 4.5× las cuentas núcleo. En el dashboard la cancelación se leía como problema geográfico; al segmentar aparece que también es de **tipo de cliente**, concentrado justo en quienes compran el producto de mayor valor. **No es visible desde ningún gráfico agregado.**

**Validación externa (variables excluidas del modelo):** los Premium ocasionales están en Colombia y Perú (36.4% cada uno), **cero en México** —el país con menor cancelación— y **ninguno es `Independent`**. Como esas variables no entraron al entrenamiento, el patrón no puede ser artefacto. *Cautela: con n=11, un solo caso mueve los porcentajes.*

### Honestidad obligatoria

- Silhouette **0.337 es moderado**: fronteras difusas. Sirve para diseñar políticas comerciales, **no para decidir sobre un cliente individual**. Un silhouette de 0.8 aquí sería motivo de sospecha, no de celebración.
- n=82, y el segmento clave tiene 11.
- Sin costos ni márgenes → todo es ingreso, no rentabilidad.
- Un solo año → es una foto, no una película. No hay churn ni crecimiento.
- Sin motivo de cancelación → se mide cuánto y dónde, nunca por qué.
- Solo 4 de 5 categorías: `Team Sports` está en el generador pero el bucle corta en 120 productos (4×30).

---

## 6 · Cierre

**README.md** con: resultados en una página, reproducción paso a paso, estructura, decisiones técnicas justificadas, limitaciones y supuestos declarados (USD, `cart` = orden, canceladas fuera del revenue realizado, bordes $50/$200 en Mid).

**Verificación final:** script que contrasta **cada cifra** del README contra la base de datos antes de dar por cerrado. Un README con un número que no cuadra es peor que no tenerlo.

**Commits por parte**, no uno solo al final — el enunciado valora *clean commit history*.

**Opcional:** deck de defensa A vs B (22 slides con notas del orador anticipando repreguntas). Paleta con significado: cereza para la opción descartada, navy para la elegida. En fondos oscuros usar el cereza aclarado — el original no tiene contraste suficiente.

---

## 7 · Checklist de puntos de control

```
API                    120 / 100 / 200
staging                733 líneas
profiling              12 nulos · 0 duplicados · 0 huérfanos
transform              721 × 35 · 200 órdenes
validate               18/18 OK
revenue realizado      $3,640,407.45
revenue cancelado      $533,851.47  (12.8%)
retailers              100 registrados / 85 con orden / 82 con revenue
Premium                30.9% del revenue · solo Footwear
cancelación            Chile 18.2 · Perú 17.9 · México 5.0
Pareto                 34 de 82 = 70%  ·  rango 392×
Opción B               R² 0.498 · precio 0.980 · cantidad −0.120
Opción A               silhouette 0.337 · Ward 95.1%
segmentos              35 / 11 / 36  →  70.6% / 11.3% / 18.1%
Premium ocasionales    cancela 30.4%
```

Si algún número no coincide, **parar y averiguar por qué** antes de seguir. Casi siempre significa que se ejecutó `generate_data.py` y los datos ya no son los mismos.
