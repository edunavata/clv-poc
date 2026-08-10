# Veredicto Edge A — regla `edge-a-v1`

**Fecha del run**: 2026-08-10 · **commit**: `e3e8ffd` · registrado en `backtest_runs`
(`is_primary_rule = true`). Todo lo que sigue se re-deriva con
`uv run python -m analysis.backtest` sobre `data/odds.duckdb`. Backtest offline: **0
créditos de API**.

## Veredicto en una línea

**Inconcluso a este N.** La regla pre-registrada dispara **9 apuestas en 9 eventos**,
con CLV medio **+4,77%** e intervalo clusterizado por evento **[−0,79%, +11,08%]**. El
intervalo cruza el 0: los datos son compatibles tanto con edge como sin él. No es un
resultado negativo, es falta de observaciones.

## Qué se mide y por qué así

El número que este proyecto reportaba antes (−7,15% histórico, −6,64% en la DB actual)
es el **margen medio de las soft books**, no una medida de señal. Promediar el CLV de
todos los snapshots equivale a apostar a todos los outcomes de todos los mercados, y a
eso siempre se le come el vig. El hit-rate global del 9% lo confirma.

El edge, si existe, no es una propiedad de los snapshots: es una propiedad de una
**regla**. Un snapshot es una observación; una apuesta es una decisión. La pregunta
correcta es si el CLV medio del subconjunto que dispara una regla mecánica es positivo.

Dos condiciones estructurales, no de palabra:

1. **La detección no ve el cierre.** `analysis/backtest.py::detect` recibe el mart
   proyectado a una whitelist de columnas del instante y lanza excepción ante cualquier
   columna de cierre. Sin eso, seleccionar mirando el CLV sería elegir a posteriori las
   capturas que ya se sabe que salieron bien: con suficientes snapshots siempre hay
   algún CLV positivo por ruido.
2. **La regla se fija antes de mirar su resultado.** `primary_rule` está en
   `config.yaml` con la fecha de pre-registro (2026-08-10), elegida con la distribución
   de disparos de M0 delante y antes de calcular ningún CLV sobre su selección.

## La regla

```yaml
version: edge-a-v1
threshold: 0.02                 # cuota soft vs fair de-vig de Pinnacle del MISMO instante
dedup_policy: first_per_selection
min_minutes_to_commence: 30     # fuera la ráfaga de cierre
```

`edge_live = soft_odds × pinnacle_live_fair_prob − 1`, con el fair calculado de-vigando
el mercado completo de Pinnacle en ese `captured_at`. Si en ese instante el mercado de
Pinnacle está incompleto, `edge_live` es NULL y no dispara: un NULL honesto antes que
una probabilidad sesgada. Sin backfill ni matching por proximidad.

## Datos

| | |
|---|---|
| Ventana de captura | 2026-07-06 → 2026-08-09 (34 días) |
| Filas del mart | 103.900 |
| Con carril live utilizable (`edge_live` no NULL) | 70.725 (68,1%) |
| Eventos | 365 (279 con cierre de Pinnacle válido) |
| Deportes | MLB (61.978 filas), MLS (41.271), Mundial (651) |
| Cadencia de captura | poll cada 3h + ráfaga de cierre |

## Resultado de la regla primaria

| | |
|---|---|
| Snapshots evaluados | 103.900 |
| Apuestas (tras dedup) | 9 |
| Eventos (**N efectivo**) | 9 |
| Apuestas sin cierre medible (excluidas y contadas) | 11 |
| CLV medio | **+4,77%** |
| IC95 bootstrap por evento | **[−0,79%, +11,08%]** |
| IC95 naive por fila | [−1,45%, +10,99%] |
| Hit-rate | 88,9% |

Por book:

| book | apuestas | eventos | CLV medio | IC95 |
|---|---|---|---|---|
| betvictor | 2 | 2 | +12,65% | [+0,02%, +25,28%] |
| marathonbet (**control**) | 3 | 3 | +0,23% | [−11,36%, +8,49%] |
| williamhill | 4 | 4 | +4,24% | [+3,14%, +5,33%] |

El control se comporta como se pre-registró: marathonbet opera casi-sharp y su CLV
condicionado queda pegado a 0. Si hubiera salido tan "rentable" como las soft, la
sospecha razonable sería un fallo del cálculo antes que un retraso real de las soft
books. Con 3 apuestas, eso sigue siendo una señal débil, no una confirmación.

## Sensibilidad (no es el veredicto)

Barrido de umbral, dedup y lead-time fijos:

| umbral | apuestas | eventos | CLV medio | IC95 clusterizado |
|---|---|---|---|---|
| 0,0% | 45 | 39 | +1,81% | [+0,14%, +4,74%] |
| 1,0% | 17 | 16 | +3,86% | [+0,39%, +8,41%] |
| **2,0%** | **9** | **9** | **+4,77%** | **[−0,79%, +11,08%]** |
| 3,0% | 7 | 7 | +4,90% | [−2,28%, +13,01%] |
| 5,0% | 2 | 2 | +16,89% | [+8,49%, +25,28%] |

El patrón es monótono y consistente con la tesis de Edge A: cuanto más exigente el
umbral, mejor el CLV medio. Pero el N colapsa a la vez, y el +16,89% con 2 apuestas no
es evidencia de nada. Los umbrales 0% y 1% dan intervalos que no cruzan 0 — **no son el
veredicto**: elegirlos ahora, después de verlos, sería exactamente el ajuste al
resultado que la pre-registración existe para impedir. Lo que sí aportan es dirección
para el protocolo de la siguiente captura (ver abajo).

Sensibilidad a la política de dedup (umbral 2%):

| dedup | apuestas | eventos | CLV medio | IC95 clusterizado | IC95 naive |
|---|---|---|---|---|---|
| first_per_selection | 9 | 9 | +4,77% | [−0,79%, +11,08%] | [−1,45%, +10,99%] |
| per_episode | 10 | 9 | +4,03% | [−1,02%, +10,94%] | [−1,72%, +9,78%] |
| all_rows | 44 | 9 | +4,28% | [−1,07%, +10,90%] | **[+2,72%, +5,85%]** |

Esta última fila es la demostración empírica de por qué la estadística va clusterizada:
contando las 44 filas como independientes, el intervalo naive **excluye el 0** y el
resultado parecería significativo. Son las mismas 9 oportunidades vistas varias veces.
El intervalo clusterizado, que remuestrea eventos, sigue cruzando el 0.

## Qué NO dice este resultado

- **No dice que no exista Edge A.** Dice que con 9 apuestas no se puede afirmar nada.
- **No dice que el edge sea de +4,77%.** Ese es el punto medio de un intervalo que va
  de perder un 0,8% a ganar un 11%.
- La cadencia es parte de la tesis: se muestrea cada 3h, así que una ventana que se abre
  y se cierra entre dos polls es invisible. Un resultado negativo, cuando llegue, se
  enunciará como **"no capturable a esta cadencia"**, nunca como "no hay edge".

Matiz honesto a favor: el muestreo no es ciego, está sesgado hacia ventanas grandes y
lentas (movimientos por noticia), y la ráfaga de cierre cae en la zona de más
actividad. Encontrar edge a pesar del muestreo grueso sería un hallazgo fuerte.

## Qué haría falta para concluir

El cuello de botella no es la calidad de la señal, es el N efectivo: **9 eventos**. Con
la cadencia actual, ~34 días de captura sobre 3 deportes producen unas 9 apuestas al 2%,
es decir ~0,26 eventos/día.

- Para 30 eventos (mínimo con el que el bootstrap por evento empieza a discriminar):
  **~80 días más** al ritmo actual, o más deportes activos en paralelo.
- Restricción de cuota real, medida hoy con `get_usage()` (endpoint de coste 0):
  **332 créditos usados de 500, quedan 168** para lo que resta de mes. A intervalo de 3h
  un target cuesta ~240 créditos/mes en el peor caso (8 polls/día × 30), así que el tier
  gratuito no da para acelerar la cadencia: pasar a 1h triplicaría el gasto por target.
- La alternativa barata es alargar la captura, no acelerarla: mismo coste mensual, N
  creciendo linealmente.

Protocolo pre-registrado para la siguiente evaluación, escrito **ahora** para que no se
pueda ajustar después: repetir `edge-a-v1` sin cambios cuando el N efectivo alcance 30
eventos, y reportar ese intervalo como veredicto. El barrido de umbral seguirá siendo
sensibilidad.

## Cómo re-derivar esto

```bash
uv run python -m analysis.report      # regenera clv_snapshots (offline, 0 créditos)
uv run python -m analysis.backtest    # regla primaria; registra el run
uv run python -m analysis.backtest --sweep --no-record   # sensibilidad
```

Los números del dashboard salen de las mismas funciones (`analysis.backtest.run_backtest`),
así que no pueden discrepar de los del CLI.
