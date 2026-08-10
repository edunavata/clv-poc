# Modelo de datos

Tres tablas en `data/odds.duckdb`, con tres papeles distintos y tres reglas de escritura
distintas. La diferencia importa: mezclarlas es lo que permite mirar el futuro sin darse
cuenta.

```
snapshots          lo que se vio           append-only, nunca se toca
   │
   │  analysis/report.py (devig + join del cierre)
   ▼
clv_snapshots      lo que significa        full refresh, regenerable
   │
   │  analysis/backtest.py (regla de detección + estadística)
   ▼
backtest_runs      lo que se concluyó      append-only, libro de veredictos
```

## `snapshots` — la materia prima

Una fila por (instante de captura, book, mercado, outcome). Sin cálculos encima: cuota
tal cual la publicó la casa. **Append-only y jamás se sobrescribe** — es el único
registro de qué precio existía en un momento dado, y reescribirlo destruiría el
experimento.

De aquí sale todo lo demás, así que si se corrompe no hay vuelta atrás. Las otras dos
tablas se pueden borrar y reconstruir.

Sutileza que ya causó un bug: **los partidos se aplazan**. Cada fila guarda el
`commence_time` vigente en su captura, así que un mismo evento puede tener varios. El
kickoff canónico es el de la captura más reciente (`LATEST_COMMENCE_CTE`, `storage/db.py`);
usar el de cada fila mezcla horarios viejos y hace pasar por "cierre" un sondeo tomado
horas antes del inicio real.

## `clv_snapshots` — el mart, con dos carriles

Una fila por snapshot **de una soft book**, enriquecida. Full refresh por deporte: se
borra y se reescribe entera en cada `analysis.report`. Es derivada al 100% y por eso se
puede regenerar sin pérdida.

Lo importante no son las columnas sino que hay **dos carriles con permisos distintos**:

| carril | columnas | qué información contiene | quién puede mirarlo |
|---|---|---|---|
| **cierre** | `pinnacle_closing_odds`, `pinnacle_fair_prob`, `clv`, `is_valid_closing_benchmark` | posterior al instante | solo **validación** |
| **live** | `pinnacle_live_odds`, `pinnacle_live_fair_prob`, `edge_live` | del propio instante | solo lo mira la **detección** |

El carril live es NULL cuando el mercado de Pinnacle está incompleto en ese `captured_at`
— sin backfill, sin buscar el precio más cercano en el tiempo. Un NULL honesto antes que
una probabilidad inventada.

El emparejamiento entre soft y Pinnacle es por **igualdad exacta de `captured_at`**, lo
cual solo es legítimo porque ambos vienen de la misma llamada a la API y comparten
timestamp por construcción.

`clv` es NULL exactamente cuando `is_valid_closing_benchmark` es false (cierre capturado
a más de 15 min del inicio). Las filas no se borran: se marcan.

## `backtest_runs` — el libro de veredictos

**Grano: una fila = una ejecución de la regla sobre todo el mart.** No es una tabla de
apuestas ni de eventos. Cada fila dice: *ejecuté esta regla, con este código, sobre estos
datos, y salió esto.* Append-only, sin PK, sin UPDATE ni DELETE — dos ejecuciones
idénticas son dos filas, porque es un registro de hechos, no un cache de resultados.

Las 16 columnas son cuatro grupos con papeles distintos.

### 1. Identidad: qué se ejecutó

```
run_at        cuándo
git_commit    con qué código (git rev-parse HEAD)
rule_params   con qué parámetros -- JSON del dataclass entero
rule_version  denormalizado del JSON, para filtrar sin parsear
```

`rule_params` es `json.dumps(asdict(rule), sort_keys=True)`:

```json
{"books": null, "dedup_policy": "first_per_selection", "markets": null,
 "min_minutes_to_commence": 30, "sports": null, "threshold": 0.02,
 "version": "edge-a-v1"}
```

Se guarda el dataclass **entero**, no los campos que interesaban ese día. Si mañana
`DetectionRule` gana un campo, los runs viejos siguen diciendo exactamente qué se
ejecutó: un JSON sin ese campo es informativo (no existía), mientras que columnas fijas
obligarían a un ALTER y a rellenar el pasado con suposiciones. `sort_keys=True` para que
dos runs idénticos produzcan strings idénticos y se puedan comparar con `=`.

### 2. `is_primary_rule`: el veredicto frente al ruido

`true` = la regla pre-registrada tal cual está en `config.yaml`. `false` = cualquier
override por CLI (`--threshold`, `--dedup`, `--sweep`).

Es la columna que hace útil la tabla. Sin ella sería una lista donde cualquiera puede
señalar el `+16,89%` del umbral 5% y llamarlo resultado. Con ella, la separación entre
veredicto y curva de sensibilidad está **en los datos**, no en la memoria de quien lo
ejecutó.

### 3. Los tres recuentos

```
n_rows       snapshots evaluados        -- observaciones
n_bets       decisiones tras dedup      -- apuestas
n_events     partidos distintos         -- N efectivo
n_excluded   disparadas sin cierre medible
```

Están los tres porque el error original del proyecto fue confundir el primero con el
segundo. Que viajen juntos en cada fila obliga a leer el CLV medio al lado del N que lo
sostiene.

`n_excluded` no es un contador de errores: es lo que se pierde al validar. Guardarlo
impide que un run "limpio" esconda que descartó la mitad de sus apuestas.

### 4. Métricas: dos intervalos a propósito

```
mean_clv                       media directa sobre las apuestas
ci_low / ci_high               bootstrap percentil remuestreando EVENTOS enteros
                               sobre las medias por evento     <- el veredicto
naive_ci_low / naive_ci_high   IC normal tratando cada fila como independiente
                                                               <- el sobreconfiado
hit_rate                       fracción de apuestas con CLV > 0
by_book                        JSON anidado
```

El clustering vive en el **intervalo**, no en el punto: `mean_clv` es
`bets["clv"].mean()` a secas, mientras que `ci_low`/`ci_high` remuestrean eventos
completos y promedian medias por evento. Con la regla primaria los dos coinciden porque
cada evento aporta exactamente una apuesta, pero con dedup `all_rows` no: ahí el punto
pondera por número de filas y el intervalo no.

Dos casos devuelven `(None, None)` en el intervalo clusterizado: menos de dos eventos
(no hay variación entre clusters que remuestrear, y un intervalo de anchura cero se
leería como certeza absoluta) y menos de dos filas en el naive. La semilla del bootstrap
es fija y explícita para que el mismo run se re-derive idéntico.

El intervalo naive se guarda **aunque sea el incorrecto** porque es la prueba de por qué
hace falta el otro: con dedup `all_rows` da [+2,72%, +5,85%] y excluye el 0, sobre 44
filas que son 9 oportunidades vistas varias veces. Es el intervalo que uno obtendría por
descuido, y la distancia entre ambos mide cuánto engaña. Borrarlo sería borrar la
evidencia.

`by_book` va como JSON en vez de tabla hija: son 3-4 filas por run, siempre se leen junto
al padre y nunca se consultan solas. Una tabla hija exigiría FK y JOIN para cero
beneficio.

Las métricas son nullable (`mean_clv DOUBLE`, sin NOT NULL) porque una regla puede no
disparar. Cero apuestas es un resultado, no un fallo.

### Lo que deliberadamente NO se guarda

**Las apuestas individuales.** El mart es full-refresh y la regla determinista, así que
las apuestas se re-derivan cuando hagan falta (`analysis.backtest.bet_ledger`, o
`--list` en el CLI). Materializarlas crearía una segunda tabla derivada que se queda
stale en cuanto `analysis.report` regenera el mart, y entonces existirían dos versiones
del mismo hecho sin forma de saber cuál miente.

## Deudas conocidas de `backtest_runs`

Ninguna afecta a los números ya publicados — los runs actuales son de la misma tarde, con
el mart en el mismo estado — pero conviene cerrarlas antes de la próxima evaluación.

1. **No hay huella de los datos.** Se guarda el commit del código, no el estado de la BD.
   Con capturas nuevas, el mismo commit y los mismos params dan otro número. `n_rows` es
   la única pista y es débil. Una columna `data_through` con el `max(captured_at)` del
   mart lo cerraría.
2. **`rule_version` engaña en los barridos.** Las filas del sweep llevan `edge-a-v1` con
   umbrales del 0% al 5%, porque la versión nombra la regla pre-registrada mientras el
   umbral real vive en `rule_params`. Filtrar por `rule_version` sin mirar
   `is_primary_rule` mezcla cosas distintas.
3. **El INSERT es posicional**: 16 `?` contra el orden del DDL, misma fragilidad que los
   offsets de tupla de `analysis/report.py`. Mover una columna del schema sin tocar
   `run_record` graba un run mal sin lanzar error. Nombrar las columnas en el INSERT lo
   cierra.

## Consultarlo

```bash
uv run python -m analysis.backtest            # añade un run primario
uv run python -m analysis.backtest --list --no-record   # las apuestas, sin escribir
```

El historial completo está en la página **Backtest** del dashboard. A mano:

```sql
SELECT run_at, rule_version, n_bets, n_events, mean_clv, ci_low, ci_high
FROM backtest_runs WHERE is_primary_rule ORDER BY run_at DESC;
```
