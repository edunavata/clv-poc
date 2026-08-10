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

Lo que el guardrail **no** resuelve: cuando la trayectoria se corta, el cierre sigue
gastando en eventos cuya pata de trayectoria nunca se capturó, y esos créditos no producen
nada. Filtrar el cierre por "¿tengo trayectoria de este evento?" lo arreglaría; no está
implementado y queda anotado aquí como pendiente.

## La partida que sobra: 95% del cierre no valida nada

Medido sobre el mart: **365 eventos capturados, 17 disparan la regla** (`edge_live ≥ 2%` a
≥30 min, en un snapshot de trayectoria). Es el 4,7%.

El sondeo de cierre se ejecuta para **todos** los eventos del tablero. Así que el 95,3% del
gasto de cierre — la partida dominante del presupuesto — produce un benchmark para un
evento que no tiene ninguna apuesta que validar. No es que sea poco eficiente: no entra en
el veredicto por ninguna vía.

Filtrar el cierre por "¿este evento tiene ya una apuesta detectada?" es un cambio grande y
seguro de razonar, pero **no está implementado** (anotado aquí como propuesta):

- Se puede decidir en el momento en que hoy ya se hace el recheck de aplazamientos, justo
  antes de gastar el crédito (`daemon.run_capture_job`, `/events` coste 0).
- **No viola la separación detección/validación.** La consulta lee salida de detección
  (`edge_live`, que solo mira el instante), nunca una columna de cierre, y la apuesta ya
  está fijada antes de que el sondeo ocurra. La dirección prohibida es la contraria: que la
  detección vea el cierre.
- Coste de cierre de `mlb_2026`: de ~12,3 instantes/día a ~1. El presupuesto pasaría de "no
  cabe ni un target" a "caben los dos con margen", y la partida dominante volvería a ser la
  trayectoria — que es donde el gasto sí compra apuestas.

Lo que cuesta, y por qué la decisión no es trivial:

- **Es irreversible por evento.** Sin backfill, un evento cuyo cierre no se capturó no se
  puede validar nunca. Bajar el umbral de la puerta más adelante no recupera el pasado.
- **Mata el barrido de sensibilidad por debajo del umbral de la puerta.** Mitigación: poner
  la puerta más abajo que la regla. Eventos con al menos un disparo de trayectoria, por
  umbral: `≥2%` 17 (4,7%), `≥1,5%` 21 (5,8%), `≥1%` 24 (6,6%), `≥0,5%` 32 (8,8%), `≥0%` 50
  (13,7%). Una puerta al 1% conserva el barrido hasta el 1% y aun así recorta ~93% del
  gasto de cierre.
- **Deja de poder calcularse el CLV medio global** (el número del vig, ~−7%). CLAUDE.md ya
  dice explícitamente que ese número no es el resultado, así que el coste es de
  diagnóstico, no de veredicto.

## N requerido, medido

Con las 9 apuestas de `edge-a-v1`: μ = 4,77%, **σ = 9,52%** (por apuesta).

| Objetivo | Fórmula | N eventos |
|---|---|---|
| Significancia al 95% | `(1,96 σ/μ)²` | **15** |
| + potencia 80% | `(2,8 σ/μ)²` | **31** |

Son 22 eventos más que los 9 actuales. A 0,26 eventos/día son ~85 días; con el gasto de
cierre saneado y ambos targets activos, bastante menos. El techo de 500 créditos/mes es una
restricción real que hay que documentar, pero **no** hace inalcanzable el N necesario.
