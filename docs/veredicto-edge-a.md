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

### Las 9 apuestas, una a una

`captured_at` es el instante de la decisión; `soft` y `pinn` son lo que pagaban la casa
soft y Pinnacle **en ese mismo instante**; `edge` es lo que la regla vio y por lo que
disparó. `cierre` y `CLV` se conocen después y no intervienen en la decisión.

| captured_at | evento | outcome | book | T− | soft | pinn | edge | cierre | CLV |
|---|---|---|---|---|---|---|---|---|---|
| 19-07 07:52 | San Jose Earthquakes–Orlando City SC | Orlando City SC | betvictor | 92,8 h | 5,75 | 5,15 | +5,68% | 4,43 | **+25,28%** |
| 22-07 19:30 | New York Yankees–Pittsburgh Pirates | New York Yankees | marathonbet | 5,7 h | 1,67 | 1,60 | +2,30% | 1,58 | +3,57% |
| 22-07 19:52 | Columbus Crew SC–New York City FC | Columbus Crew SC | marathonbet | 5,8 h | 2,07 | 1,92 | +4,32% | 2,26 | **−11,36%** |
| 22-07 19:52 | Charlotte FC–Atlanta United FC | Atlanta United FC | marathonbet | 6,5 h | 3,78 | 3,55 | +2,89% | 3,37 | +8,49% |
| 29-07 21:40 | San Diego Padres–Colorado Rockies | San Diego Padres | williamhill | 0,5 h | 1,62 | 1,55 | +2,50% | 1,54 | +3,16% |
| 31-07 04:03 | Sporting Kansas City–Houston Dynamo | Draw | betvictor | 46,6 h | 3,70 | 3,38 | +4,24% | 3,58 | +0,02% |
| 01-08 22:05 | Los Angeles Angels–Milwaukee Brewers | Milwaukee Brewers | williamhill | 5,6 h | 1,80 | 1,69 | +4,33% | 1,68 | +5,15% |
| 04-08 22:03 | Cleveland Guardians–New York Mets | New York Mets | williamhill | 2,6 h | 2,30 | 2,19 | +3,12% | 2,19 | +3,12% |
| 08-08 16:03 | Pittsburgh Pirates–New York Mets | New York Mets | williamhill | 8,6 h | 2,20 | 2,11 | +2,18% | 2,04 | +5,51% |

Se re-genera con `uv run python -m analysis.backtest --list --no-record`, y es la misma
tabla que muestra el dashboard (sale de `bet_ledger`, que comparte `detect()` con el
veredicto).

Dos cosas que la tabla enseña y el agregado esconde:

- **Una apuesta domina la media.** El +25,28% de betvictor vale más que el resto juntas:
  sin ella la media de las 8 restantes es **+2,21%**, no +4,77%. Con N=9 eso no es una
  anomalía a descartar — es la razón de que el intervalo llegue hasta el +11%.
- **La única pérdida grande (−11,36%) es del control.** marathonbet opera casi-sharp: su
  precio ya estaba cerca del correcto y el movimiento posterior fue en contra. Es el
  comportamiento pre-registrado para el control, no un fallo.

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

### Las 11 que no se pudieron medir

La regla disparó 20 veces; 9 llegaron al veredicto. Las otras 11 se cuentan aquí en vez
de descartarse en silencio, y la causa importa porque cada una se arregla distinto:

| causa | apuestas | detalle |
|---|---|---|
| Apagón de captura del 24 al 27 de julio | 5 | 4 días sin un solo poll. El último precio de Pinnacle de esos 3 eventos del 26-07 es de 65-69 h antes del inicio. |
| Sistema aún sin ráfaga de cierre operativa | 2 | 14-07 (1 solo poll en todo el día) y 18-07 (último poll 4,8 h antes). |
| Kickoff reprogramado | 1 | Inter Miami–Columbus Crew: el inicio pasó de 01:30 a 02:10 y el cambio se vio a las 02:24, ya pasada la hora original. La ráfaga se ejecutó a T−6/T−2 del horario viejo, así que el cierre queda a 40 min del bueno. |
| Partido aún sin jugar | 3 | Eventos del 16-08. No es un fallo: se resuelven solos. |

**8 de 20 apuestas (40%) se pierden por captura, no por falta de disparos.** Ninguna es
un problema de la regla, y ninguna se descarta a mano: el criterio de cierre válido
(≤ 15 min) se aplica igual a todas antes de mirar su CLV.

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

## Descomposición del +4,77%: casi todo es hueco estático, no rezago corregido

Añadido 2026-08-11, a raíz de una revisión externa del PR de coste. Es el análisis que más
matiza el resultado y no estaba hecho.

`edge_live` y `clv` usan la **misma** cuota soft y difieren solo en el benchmark de
Pinnacle: el fair del instante frente al fair de cierre. Así que `clv − edge_live` mide
exactamente una cosa: **cuánto se movió Pinnacle a nuestro favor entre la detección y el
cierre**. Ese movimiento es el mecanismo de Edge A. El resto es un hueco de precio que ya
estaba ahí cuando se detectó.

| Componente | Media |
|---|---|
| `edge_live` — hueco estático en el instante de detección | **+3,51%** |
| movimiento de Pinnacle a favor (`clv − edge_live`) | **+1,26%** (mediana +0,82%) |
| `clv` — total | **+4,77%** |

Y el movimiento se sostiene entero sobre una apuesta: **quitando el outlier de +25,28%, el
movimiento medio de Pinnacle es −1,03%.** Es decir, en 8 de las 9 apuestas Pinnacle no se
movió hacia nosotros de media; se movió en contra.

Consecuencia: los ~3,5 puntos que dominan el resultado son un diferencial de precio
persistente entre la soft book y Pinnacle, no una ineficiencia que el mercado corrige
después. Y ese diferencial persistente es precisamente donde vive la limitación que
`analysis/report.py` ya documenta: el de-vig multiplicativo sobre un h2h de 3 vías con
outcomes incompletos sesga el fair. **No se puede distinguir hoy** un edge real de un
artefacto de de-vig, y el pipeline no da para separarlos a este N.

Corolarios sobre estadísticos que parecen apoyar el resultado y no lo hacen tanto:

- **Hit-rate 8/9.** Un test de signos daría p = 0,039 a dos colas, que parece fuerte. Pero
  es en buena medida mecánico: la regla selecciona `edge_live ≥ 2%`, así que si Pinnacle no
  se mueve, `clv ≈ edge_live > 0` **por construcción**. El hit-rate mide sobre todo que el
  hueco estático sobrevive al cierre, no que exista rezago.
- **Jackknife de la media**: quitando cada apuesta, la media va de **+2,21%** (sin el
  outlier) a **+6,79%** (sin el −11,36%). Mediana +3,57%. El signo es estable; la magnitud
  no.

### CLV por casa, y el control interno funcionando

| Casa | Apuestas | CLV medio |
|---|---|---|
| `betvictor` | 2 | +12,65% |
| `williamhill` | 4 | +4,24% |
| `marathonbet` | 3 | **+0,23%** |

`marathonbet` es el control near-sharp declarado en CLAUDE.md, y sale en **+0,23% ≈ 0**,
que es exactamente lo que predice la tesis para una casa que no rezaga. Es la primera
señal de validez de constructo que da el pipeline, y viene de un control fijado a priori.

Pero abre dos problemas de método que hay que resolver **antes** de la próxima evaluación,
no después de ver el resultado:

1. **El control está dentro del tratamiento.** `marathonbet` está en `soft_books`, así que
   sus 3 apuestas a CLV≈0 entran en la media pre-registrada y la diluyen. Excluirlo daría
   +7,04% sobre 6 apuestas — y ese número es **post-hoc, no es veredicto**, se anota solo
   para dejar constancia de cuánto pesa la decisión. Que un control declarado cuente como
   tratamiento es un defecto de la especificación, pero corregirlo ahora que ya se sabe
   que sube la media sería ajustar la regla al resultado. Se decide y se pre-registra para
   la siguiente evaluación, con la elección escrita antes de recalcular nada.
2. **Añadir casas cambia la población, no solo el N.** El 2026-08-11 `mls_2026` pasó de 4 a
   9 soft books (coste 0, ver [presupuesto-creditos.md](presupuesto-creditos.md)). Los
   parámetros de `edge-a-v1` no se tocan, pero el universo del que sale la muestra sí. Y
   hay un riesgo dirigido: `fanduel`, `draftkings` y `betmgm` son casas de alto volumen, y
   si resultan near-sharp aportarán disparos con CLV≈0 como `marathonbet`, subiendo el N y
   bajando la media a la vez. El prior "retail US de alto volumen ⇒ rezaga" no está
   verificado; es una hipótesis, y las 5 casas nuevas son su test.

## Qué haría falta para concluir

El cuello de botella no es la calidad de la señal, es el N efectivo: **9 eventos**. Con
la cadencia actual, ~34 días de captura sobre 3 deportes producen unas 9 apuestas al 2%,
es decir ~0,26 eventos/día.

- Para 30 eventos (mínimo con el que el bootstrap por evento empieza a discriminar):
  **~80 días más** al ritmo actual, o más deportes activos en paralelo.
- Restricción de cuota real, medida con `get_usage()` (endpoint de coste 0):
  **332 créditos usados de 500** el 2026-08-10; **336 de 500** el 2026-08-11.
- **Corrección (2026-08-11)**: el modelo de coste que había aquí —"~240 créditos/mes por
  target a intervalo de 3h (8 polls/día × 30)"— solo contaba la trayectoria e ignoraba el
  sondeo de cierre, que cuesta 1 crédito por instante de kickoff distinto y no depende de
  la cadencia. Con MLB activo el cierre era el 72% del gasto: 226 llamadas de cierre
  frente a 86 de trayectoria en agosto 1-9. El gasto real era ~1.040/mes, no ~480. Modelo
  correcto y medición por target en [presupuesto-creditos.md](presupuesto-creditos.md).
- Eso invierte la conclusión de este bullet: acelerar la cadencia es **más barato** de lo
  que se pensaba (el término que domina no escala con ella), y activar un target denso es
  mucho más caro. Lo que no cabe en el tier gratuito es tener MLB y MLS a la vez, no una
  cadencia más rápida.
- La alternativa barata sigue siendo alargar la captura: mismo coste mensual, N creciendo
  linealmente.
- **Y una palanca que no cuesta créditos**: el 40% de las apuestas disparadas se pierde
  al validar por fallos de captura (ver arriba), casi todo por el apagón de 4 días. Con
  uptime del daemon esas 8 habrían sido observaciones válidas — 17 en vez de 9. Vigilar
  que el daemon no se caiga rinde más, a coste cero, que cualquier ajuste de la regla.

Protocolo pre-registrado para la siguiente evaluación, escrito **ahora** para que no se
pueda ajustar después: repetir `edge-a-v1` sin cambios cuando el N efectivo alcance 30
eventos, y reportar ese intervalo como veredicto. El barrido de umbral seguirá siendo
sensibilidad. Y con los números de σ = 9,52% medidos aquí, los umbrales de N son
**15 eventos** para significancia al 95% y **31** para potencia 80% — los 30 de arriba son
el número correcto por casualidad, no por cálculo.

Tres cláusulas añadidas el 2026-08-11, antes de tener un solo dato nuevo:

1. **Cohortes de casas separadas.** El 2026-08-11 `mls_2026` pasó de 4 a 9 soft books, así
   que el veredicto reportará la cohorte de 4 casas y la de 9 **por separado**, y solo
   después el pooled. Mezclarlas sin más convertiría un cambio de población en un cambio de
   resultado sin que nada avisara.
2. **La decisión sobre `marathonbet` se toma antes de recalcular.** Está declarado control
   near-sharp y está dentro de `soft_books`. La opción por defecto es **dejarlo dentro** —
   es lo que dice la regla pre-registrada, y sacarlo ahora que se sabe que sube la media
   sería ajuste al resultado. Si se decide sacarlo, se escribe aquí con fecha, se le cambia
   la versión a la regla (`edge-a-v2`) y el resultado viejo no se borra.
3. **La descomposición `clv − edge_live` se reporta siempre**, junto con la media. Un
   resultado positivo cuyo movimiento de Pinnacle sea ≈0 no es evidencia de rezago, es un
   hueco de precio persistente compatible con sesgo de de-vig, y hay que decirlo en la misma
   frase que el número.

## Cómo re-derivar esto

```bash
uv run python -m analysis.report      # regenera clv_snapshots (offline, 0 créditos)
uv run python -m analysis.backtest    # regla primaria; registra el run
uv run python -m analysis.backtest --list --no-record    # las apuestas, una a una
uv run python -m analysis.backtest --sweep --no-record   # sensibilidad
```

Los números del dashboard salen de las mismas funciones (`analysis.backtest.run_backtest`),
así que no pueden discrepar de los del CLI.
