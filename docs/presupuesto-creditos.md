# Presupuesto de créditos: el modelo de coste correcto

**Fecha**: 2026-08-11. Sustituye al modelo que circulaba en `README.md` y en
`docs/veredicto-edge-a.md` ("~240 créditos/mes por target activo a cadencia de 3h"), que
estaba **indexado a la variable equivocada** y subestimaba el gasto real en ~3×.

## El error

El modelo viejo era `8 polls/día × 30 = 240 créditos/mes por target`, es decir
`24 / poll_interval_hours × 30`. Solo cuenta la **trayectoria**.

El daemon hace dos clases de captura (`scheduler/planning.py::plan_capture_times`), y la
que no estaba en el modelo es la que domina el gasto:

| Clase | Qué la dispara | Coste |
|---|---|---|
| Trayectoria | el reloj: cada `poll_interval_hours` | `24 / poll_interval_hours` por día y target |
| **Cierre** | **cada instante de kickoff distinto** | **1 por instante de kickoff y día** |

El coste de cierre **no depende de `poll_interval_hours` en absoluto**. Depende de la
densidad del calendario del target. Con `world_cup_2026` (10 eventos en dos semanas) era
ruido y el modelo viejo se sostenía por accidente. Al activar `mlb_2026` (~15 partidos
diarios) el término de cierre pasó a ser el 72% del gasto y el modelo dejó de describir
la realidad, sin que nada avisara.

Medido sobre la DB, agosto 1-9: **226 llamadas de cierre frente a 86 de trayectoria**.

## El modelo correcto

```
créditos/mes por target ≈ 30 × ( instantes_de_kickoff_por_día
                               + 24 / poll_interval_hours
                               − solapes )
```

Tres cosas que el modelo viejo no tenía:

1. **`instantes_de_kickoff_por_día`** es el término dominante en targets densos. Cuenta
   instantes, no partidos: varios kickoffs a la misma hora comparten una sola llamada
   (`plan_capture_times` los agrupa y los atribuye todos a esa captura).
2. **La ráfaga de cierre nunca se adelgaza** (R7). Es deliberado: un dedup ciego al rol
   tiraría el cierre de un evento a favor del de su vecino. Así que ese término no se
   puede recortar con parámetros, solo con menos targets o targets menos densos.
3. **`solapes`**: la trayectoria sí se adelgaza contra cualquier instante ya aceptado con
   menos de 4 min de diferencia. Con un calendario denso esto recorta trayectoria de
   forma notable — y al reducir la ráfaga de [6, 2] a [3] el adelgazamiento baja, así que
   la trayectoria **sube** un poco. Efecto de segundo orden, medido con
   `python -m scheduler.preview`: 5 → 6 capturas de trayectoria en la misma ventana.

Además la trayectoria tiene un techo por el horizonte de discovery
(`DISCOVERY_INTERVAL_HOURS = 12`): se programa solo hasta 12h vista, pero discovery
reconstruye la agenda cada 12h, así que en régimen continuo el techo es
`24 / poll_interval_hours` por día.

## Medición por target

Instantes de kickoff distintos, agosto 1-9 (tomando el último `commence_time` conocido de
cada evento, para no contar aplazamientos dos veces):

| Target | Eventos/9d | Instantes de kickoff/9d | Instantes/día |
|---|---|---|---|
| `mlb_2026` | 137 | 111 | **12,3** |
| `mls_2026` | 16 | 12 | **1,3** |

Proyección mensual con la ráfaga ya reducida a `[3]` y `poll_interval_hours = 3`, a uptime
completo del daemon:

| Target | Cierre/mes | Trayectoria/mes (techo, menos solapes) | Total/mes |
|---|---|---|---|
| `mlb_2026` | ~370 | ~200 | **~570** |
| `mls_2026` | ~40 | ~235 | **~275** |
| Ambos (config actual) | ~410 | ~435 | **~845** |

**Presupuesto del tier gratuito: 500/mes.** La config actual no cabe ni con la ráfaga
reducida. Combinaciones que sí caben:

| Escenario | Total/mes | ¿Cabe en 500? |
|---|---|---|
| `mls_2026` solo, 3h | ~275 | sí, con margen |
| `mlb_2026` solo, 6h | ~480 | justo (~4% de margen) |
| `mlb_2026` solo, 3h | ~570 | no |
| Ambos, cualquier cadencia | ≥705 | no |

El trade-off no es de cadencia, es de target: MLB da N rápido (137 eventos en 9 días
frente a 16 de MLS) pero su término de cierre se come el 74% del presupuesto por sí solo.

## Consecuencia para la cadencia

El modelo viejo llevaba a una conclusión falsa —"pasar a 1h triplicaría el gasto"— que
solo es cierta para el término de trayectoria. Con el modelo correcto:

- Acelerar la cadencia es **más barato de lo que parecía** en targets densos, porque el
  término que no escala con la cadencia ya se está pagando.
- Añadir un target denso es **mucho más caro de lo que parecía**, y es el error que ya se
  cometió: activar MLB con el modelo viejo predecía +240/mes y costó ~740/mes de cierre.

Antes de activar un target nuevo, contar sus instantes de kickoff por día. Es el número
que decide, y `scheduler/preview.py` lo enseña sin gastar crédito.

## Cómo verificar sin gastar

```bash
python -m scheduler.preview        # lo que el daemon programaría ahora (0 créditos)
python -c "from client.odds_api import OddsApiClient; print(OddsApiClient().get_usage())"
```

`get_usage()` lee los headers de `/sports`, que tiene coste 0. `preview` reusa la misma
función pura de planificación que el daemon, así que su recuento de cierre/trayectoria no
puede divergir del gasto real.

## Guardrail

`scheduler/capture.py::capture_target` tiene dos suelos:

- **duro** (`remaining < coste`): aborta cualquier captura. Sin crédito no hay llamada.
- **blando** (`min_remaining_credits`, 20 en `config.yaml`): reserva que **solo el cierre**
  puede gastar. La trayectoria se corta primero.

Ese orden es el correcto, y la razón no es obvia: un evento entra en el veredicto solo si
tiene **ambas patas** — una apuesta detectada en un snapshot de trayectoria (`edge_live ≥
umbral`, a ≥30 min del pitido) **y** un benchmark de cierre válido para ese mismo evento.
Con la cuota justa, gastar en trayectoria crea apuestas que ya no se podrán validar,
mientras que gastar en cierre completa pares cuya primera pata ya está pagada.

Con la cuota agotándose, el efecto es que el mes se cubre entero hasta donde llega el
crédito y luego se para: la trayectoria cae primero y el cierre sigue completando pares con
la reserva. No hay un modo degradado más fino, y por la sección siguiente tampoco conviene
inventarlo recortando cierre.

## La puerta de cierre: propuesta descartada por medición

La idea era: de 365 eventos capturados solo 17 disparan la regla (4,7%), así que el ~95%
del gasto de cierre produce benchmarks de eventos sin ninguna apuesta que validar. Filtrar
el cierre por "¿este evento ya tiene apuesta detectada?" recortaría la partida dominante
~93%.

**No se implementa: la premisa es falsa.** `capture_target` guarda **todos** los eventos que
devuelve `/odds`, no solo los que `plan_capture_times` atribuyó a esa captura
(`scheduler/capture.py`, el bucle sobre `result["data"]`). La atribución solo sirve para el
recheck de aplazamientos. Es decir: **cada llamada de cierre es también una foto completa
del tablero**, y por tanto un snapshot de trayectoria gratis para todos los demás eventos.

Medido sobre `baseball_mlb`, 24,1 días: de 504 instantes de llamada, **394 son ráfaga de
cierre de algún evento** y solo 110 son trayectoria pura. Y de las 5 apuestas de MLB, **3 se
detectaron en un instante que era ráfaga de cierre de otro partido**. Recortando el cierre
por la puerta se habrían perdido esas 3.

Consecuencias que sí se sostienen:

- El gasto de cierre de un target denso **no es desperdicio**: es la trayectoria, pagada una
  vez y usada dos veces.
- Bajar `poll_interval_hours` en un target denso compra poco: la trayectoria pura ya es solo
  4,6 instantes/día frente a 16,3 de cierre, porque el dedup adelgaza los polls de reloj
  contra la rejilla de cierre que ya existe.
- Lo que **no** se puede hacer es recortar el cierre esperando conservar la detección.

## El lever gratis: los slots de bookmaker sin usar

`estimated_cost = len(markets) × ceil(len(bookmakers) / 10)`. Con `mlb_2026` en 1 mercado y
5 casas (pinnacle + 4 soft), el coste es 1. **Hay 5 slots libres que no cuestan ni un
crédito más.**

Y el rendimiento no está saturado. Eventos disparados por la regla según cuántas soft books
haya en el frame (mart completo, todas las combinaciones de las 4 actuales):

| Soft books | Eventos disparados (min / media / max) |
|---|---|
| 1 | 0 / 5,0 / 9 |
| 2 | 5 / 9,3 / 13 |
| 3 | 10 / 13,2 / 17 |
| 4 | 17 / 17,0 / 17 |

La curva es prácticamente lineal, ~+4 eventos por casa añadida, sin señal de saturación a
4. Llenar los 5 slots libres proyecta del orden de **~37 eventos disparados en vez de 17**,
por 0 créditos extra. Es el único lever del proyecto que sube N sin tocar el presupuesto.

Dos cautelas al usarlo:

- **Elegir las casas a priori, no por resultado.** Añadir casas expande la muestra (como
  añadir un target); quedarse con las que más disparan sería ajustar el universo al
  resultado. Tampoco se retira una casa por rendir poco — `winamax_fr` dispara 0 eventos y
  se queda.
- **La cobertura hay que verificarla**, no suponerla: una casa que no cotiza el deporte no
  aporta filas. `scripts/check_soft_book_coverage.py` lo confirma por 1 crédito real, con la
  confirmación interactiva que exige el guardrail de coste.

### Aplicado en MLS (verificado 2026-08-11, 1 crédito real)

Llamada a `soccer_usa_mls` con 10 casas — coste **1 crédito**, el mismo que con 5, como
predice la fórmula. Cobertura sobre los 30 eventos del tablero:

| Casa | Eventos con precio | |
|---|---|---|
| `williamhill`, `marathonbet`, `fanduel`, `betrivers` | 30/30 (100%) | |
| `betmgm` | 29/30 (96,7%) | |
| `winamax_fr` | 28/30 (93,3%) | |
| `draftkings`, `espnbet` | 15/30 (50%) | |
| `betvictor` | 9/30 (30%) | ya estaba en producción |
| `pinnacle` | 15/30 (50%) | la sharp |

El 50% de `draftkings`/`espnbet` **es el mismo 50% de Pinnacle**: los 15 eventos a corto
plazo. Confirmado sobre la DB — la cobertura de Pinnacle en MLS cae de 815 observaciones a
menos de 24h a 176 a más de 7 días. O sea que esas casas cubren justo el horizonte donde
existe sharp con el que comparar, que es el único donde `edge_live` puede no ser NULL.
`betvictor` al 30% es el mismo efecto, más marcado.

Resultado: `mls_2026` pasa de 4 a 9 soft books por **0 créditos adicionales**.

## Rendimiento medido por target

Eventos que llegan al veredicto por crédito gastado, sobre el mart actual:

| Target | Eventos capturados | Apuestas | Eventos de veredicto | Llamadas | Eventos/1.000 cr |
|---|---|---|---|---|---|
| `soccer_usa_mls` | 67 | 4 | 4 | 171 | **23,4** |
| `baseball_mlb` | 288 | 5 | 5 | 504 | **9,9** |
| `soccer_fifa_world_cup` | 10 | 0 | 0 | 32 | 0,0 |

**MLS rinde 2,4× lo que MLB por crédito**, al revés de lo que decía el argumento con el que
se activó MLB ("N crece rápido"). Dos mecanismos: el calendario denso de MLB hace que 16,3
de sus 20,9 llamadas/día sean ráfagas de cierre, que cubren tablero pero se solapan mucho
entre sí, mientras que MLS gasta casi todo en trayectoria; y el mercado 3-way de MLS ofrece
más selecciones por evento que el 2-way de MLB. Con N de 4 y 5 eventos el cociente es
ruidoso, pero apunta en una dirección clara: **para eventos por crédito conviene calendario
disperso, no denso.**

## N requerido, medido

Con las 9 apuestas de `edge-a-v1`: μ = 4,77%, **σ = 9,52%** (por apuesta).

| Objetivo | Fórmula | N eventos |
|---|---|---|
| Significancia al 95% | `(1,96 σ/μ)²` | **15** |
| + potencia 80% | `(2,8 σ/μ)²` | **31** |

Son 22 eventos más que los 9 actuales. A 0,26 eventos/día son ~85 días; con el gasto de
cierre saneado y ambos targets activos, bastante menos. El techo de 500 créditos/mes es una
restricción real que hay que documentar, pero **no** hace inalcanzable el N necesario.
