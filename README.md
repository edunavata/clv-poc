# clv-poc

Sistema de detección de edges en apuestas deportivas basado en **Closing Line Value (CLV)**. La premisa: casas "sharp" como Pinnacle fijan precios muy cercanos a la probabilidad real porque absorben volumen informado. Casas "soft" (Williamhill, Betvictor, Winamax...) tardan más en reaccionar. Ese retraso es la ineficiencia que se mide.

> El proyecto está en fase POC (Edge A): capturar datos reales y medir si existe CLV positivo consistente. No se ejecutan apuestas reales.

## Cómo se mide el edge (4 pasos)

El objetivo no es "encontrar edge", es **medir si existe y si es capturable**. Un resultado nulo bien enmarcado es un resultado válido del POC.

1. **Captura** — snapshots de Pinnacle y las soft books en la misma llamada, cada 3h más un sondeo de cierre justo antes del kickoff.
2. **Detección** — una **regla** mecánica marca qué snapshots habrían sido apuestas, usando *solo* información disponible en ese instante: cuota soft frente al fair de-vig de Pinnacle en el mismo `captured_at`.
3. **Validación** — el cierre se une **después**, ya con las apuestas fijadas, y se mide su CLV.
4. **Veredicto** — ¿el CLV medio de esas apuestas es positivo, con un intervalo que remuestrea **eventos** (no filas)?

Dos cosas que hay que tener claras al leer cualquier número de aquí:

- **Un snapshot es una observación; una apuesta es una decisión.** Promediar el CLV de todos los snapshots equivale a apostar a todos los outcomes de todos los mercados: eso mide el **margen de la casa** (~−7%), no si hay señal. El CLV cambia de papel — deja de ser la estrategia y pasa a ser el **validador** de una regla.
- **La detección jamás ve el cierre.** Está impuesto por código (`analysis/backtest.py` rechaza cualquier columna de cierre en el frame de detección), no por convención: con suficientes snapshots siempre hay algún CLV positivo por ruido, así que seleccionar a posteriori fabricaría un edge inexistente.

Veredicto actual y su protocolo de re-derivación: [`docs/veredicto-edge-a.md`](docs/veredicto-edge-a.md).

## ⚠️ Disclaimer

**Este proyecto es un ejercicio de investigación personal. No está diseñado para generar beneficio económico ni debe usarse para apostar dinero real.**

- El resultado más probable de este POC es **no encontrar ningún edge explotable**. Detectar CLV positivo consistente en mercados líquidos es extremadamente difícil; la hipótesis puede simplemente ser falsa o insuficiente a esta escala.
- Incluso si el análisis mostrase CLV positivo, eso **no implica rentabilidad real**: los datos de The Odds API tienen latencia, las cuotas que ve un apostador real incluyen limitaciones de cuenta, y la varianza a corto plazo es enorme.
- **No se debe usar este código para tomar decisiones de apuesta con dinero real.** El autor no asume ninguna responsabilidad por pérdidas derivadas de un uso distinto al de investigación.
- Las apuestas deportivas conllevan riesgo de pérdida. Si tienes o crees tener un problema con el juego, busca ayuda en [jugarbien.es](https://www.jugarbien.es) (España) o el servicio equivalente de tu país.

## Arranque rápido

```bash
# Instalar dependencias
uv sync

# Configurar clave de API
cp .env.example .env
# Edita .env y añade ODDS_API_KEY (the-odds-api.com)

# Ejecutar tests
uv run pytest

# Linter
uv run ruff check .
```

## Arquitectura

```
client/      → cliente HTTP para The Odds API (dry_run=True por defecto)
storage/     → DuckDB local: snapshots (append-only), mart clv_snapshots, backtest_runs (append-only)
scheduler/   → captura de cuotas: capture.py (one-shot/cron) + daemon.py (APScheduler)
analysis/    → devig y CLV (report.py), regla de detección y backtest (backtest.py), estadística clusterizada (stats.py)
dashboard/   → dashboard Streamlit local para visualizar resultados
scripts/     → utilidades de verificación y diagnóstico
config.yaml  → targets activos (liga + sharp + soft books) y la regla de detección pre-registrada
```

Almacenamiento local en DuckDB (`data/odds.duckdb`). Sin bases de datos gestionadas ni infraestructura cloud en esta fase. Las tres tablas y por qué cada una se escribe distinto: [`docs/modelo-datos.md`](docs/modelo-datos.md).

## Targets activos

Definidos en `config.yaml`. Añadir una liga nueva es solo editar el YAML:

| Target | Sport key | Activo | Sharp | Soft books |
|---|---|---|---|---|
| `mls_2026` | `soccer_usa_mls` | **sí** | Pinnacle | williamhill, betvictor, winamax_fr, marathonbet, draftkings, fanduel, betmgm, betrivers, espnbet |
| `mlb_2026` | `baseball_mlb` | no | Pinnacle | williamhill, betvictor, winamax_fr, marathonbet |
| `world_cup_2026` | `soccer_fifa_world_cup` | no | Pinnacle | williamhill, betvictor, winamax_fr, marathonbet |

**MLS es el único target activo** (2026-08-11). Dos razones aguantan: MLS cabe en el presupuesto (~210 créditos/mes frente a ~580-627 de MLB, sobre 500) y su mercado 3-way da más selecciones por evento que el 2-way del béisbol. La primera sale de contar instantes de kickoff, no de resultados, así que es la sólida.

Lo que **no** aguanta como prueba, aunque apunte igual: el cociente de eventos de veredicto por crédito (23,4 de MLS frente a 9,9 de MLB) descansa en N=4 y N=5 eventos. Sirve para sospechar que el argumento con el que se activó MLB —"partidos a diario, el N efectivo crece más rápido"— era falso, no para darlo por refutado.

El coste de un target **no** lo fija su cadencia, lo fija la densidad de su calendario: el sondeo de cierre cuesta 1 crédito por instante de kickoff distinto y nunca se adelgaza. `mlb_2026` cuesta ~580-627 créditos/mes a 3h frente a ~210 de `mls_2026`, sobre un presupuesto de 500 — MLB solo ya no cabe. Modelo completo y medición por target: [docs/presupuesto-creditos.md](docs/presupuesto-creditos.md). Antes de activar un target nuevo, contar sus instantes de kickoff por día con `python -m scheduler.preview` (0 créditos).

Las 9 soft books de MLS cuestan lo mismo que 4: `coste = len(markets) × ceil(len(bookmakers) / 10)`, así que 10 casas por llamada siguen siendo 1 crédito. Es el único lever que sube el N efectivo sin gastar más — la curva de eventos disparados por número de soft books es lineal (~+4 por casa) y no satura a 4. Las 5 nuevas se eligieron a priori por ser retail US de alto volumen, antes de mirar qué dispara cada una, y no se retiró ninguna de las 4 viejas.

Cobertura confirmada con llamadas reales: 2026-07-06 los 4 soft books originales tenían precio en los 6 eventos del Mundial consultados; 2026-08-11 (1 crédito, 30 eventos MLS) `fanduel` y `betrivers` al 100%, `betmgm` 96,7%, `winamax_fr` 93,3%, `draftkings` y `espnbet` al 50% — que es el mismo 50% de Pinnacle, los eventos a corto plazo, el único horizonte donde hay sharp con el que comparar. Ambas verificaciones con `scripts/check_soft_book_coverage.py`.

## Modos de captura

### Daemon (recomendado)

Proceso de larga duración que descubre eventos cada 12h, programa capturas de trayectoria (cada 3h por target) y un **sondeo de cierre** a 3 minutos antes de cada inicio. Resiliente a reinicios: reconstruye la agenda al arrancar.

El sondeo de cierre fue una ráfaga de 6 y 2 minutos hasta 2026-08-11. El punto de 6 min se retiró porque no aportaba dato, no solo porque era caro: medido sobre 1.731 outcomes en 273 eventos, la cuota de Pinnacle **no se mueve entre -6 y -2 en el 89,1% de los casos** (mediana 0,0%, media 0,113%). La referencia de cierre es estable a resolución de minutos, así que el segundo punto era una copia al doble de precio.

El punto que queda es -3 y no -2 por el misfire: con `misfire_grace_time=90` un job de -2 puede dispararse a -0,5 min, y ahí el mercado empieza a desaparecer (8,7% de las capturas en 0-0,5 min no traen Pinnacle; ya in-play, 16,1%). Con -3 el peor caso cae en -1,5 min, donde faltó Pinnacle el 0,0% de las veces. Coste medido de quedarse con un solo punto: 12 de 287 eventos (4,2%) perderían el benchmark si ese sondeo falla.

```bash
uv run python -m scheduler.daemon
```

Logs rotativos en `logs/daemon.log` (10 MB × 5 ficheros).

### Captura manual / cron

One-shot: hace su trabajo y termina. Útil para debug o para ejecutar vía cron.

```bash
# Todos los targets activos
uv run python -m scheduler.capture

# Un target concreto (debug)
uv run python -m scheduler.capture --target world_cup_2026
```

Línea cron sugerida (cada 3h):

```
0 */3 * * * cd /home/edu/code/clv-poc && /home/edu/.local/bin/uv run python -m scheduler.capture >> data/capture.log 2>&1
```

Confirma la ruta de `uv` con `which uv` antes de instalarla — el PATH mínimo de cron es fuente común de fallos silenciosos.

## Guardrail de coste

Antes de gastar crédito real, `capture.py` llama al endpoint gratuito `/sports` para leer la cuota restante. Dos suelos:

- **duro** (`remaining < coste`): aborta cualquier captura, sea cierre o trayectoria. Sin crédito no hay llamada.
- **blando** (`min_remaining_credits` en config.yaml): reserva que solo el cierre puede gastar. Si hay que recortar, se recorta trayectoria primero.

Ese orden es deliberado: un evento entra en el veredicto solo si tiene **ambas patas** — apuesta detectada en trayectoria y benchmark de cierre válido. Con la cuota justa, gastar en trayectoria crea apuestas que ya no se podrán validar; gastar en cierre completa pares cuya primera pata ya está pagada.

El cliente en `client/odds_api.py` tiene `dry_run=True` por defecto en cualquier método que consuma cuota. Solo gasta crédito si se pasa `dry_run=False` explícitamente.

## Análisis CLV

Reconstruye la tabla `clv_snapshots` (full refresh) calculando el CLV de cada snapshot soft contra el cierre fair de Pinnacle (con devig).

```bash
# Todos los targets activos
uv run python -m analysis.report

# Un target (debug)
uv run python -m analysis.report --target world_cup_2026
```

Solo se considera benchmark válido un cierre capturado ≤ 15 minutos antes del inicio. Los snapshots sin cierre válido quedan en `clv_snapshots` con `clv = NULL` e `is_valid_closing_benchmark = False`.

Cada fila lleva además el **carril live**: `pinnacle_live_odds`, `pinnacle_live_fair_prob` y `edge_live` (cuota soft frente al fair de-vig de Pinnacle en ese mismo instante). Es lo único que la detección tiene permitido mirar. Si el mercado de Pinnacle está incompleto en ese `captured_at`, las tres quedan NULL — sin backfill ni matching por proximidad.

## Backtest de la regla

Ejecuta la regla pre-registrada en `config.yaml` sobre lo ya capturado. **Offline: 0 créditos de API.**

```bash
# Regla primaria; registra el run en backtest_runs (params + commit, append-only)
uv run python -m analysis.backtest

# Las apuestas que dispara, una a una: qué se vio, por qué disparó y en qué acabó
uv run python -m analysis.backtest --list --no-record

# Sensibilidad (nunca es el veredicto)
uv run python -m analysis.backtest --sweep --no-record
uv run python -m analysis.backtest --threshold 0.03 --dedup per_episode --no-record
```

La regla vive en `config.yaml` (y por tanto en git, con commit señalable) porque su valor depende de haberse fijado **antes** de ver su resultado. Cualquier override por CLI se marca como no primario: mover el umbral hasta que el número salga bonito es la forma más fácil de fabricar un edge que no existe.

## Dashboard

Dashboard Streamlit local que lee `data/odds.duckdb` en modo read-only:

```bash
uv run streamlit run dashboard/app.py
```

Muestra:
- **Go / No-Go**: veredicto de la regla pre-registrada (CLV de las apuestas que dispara, intervalo por bootstrap de eventos, triplete snapshots/apuestas/eventos). El promedio global aparece debajo rotulado como *margen medio vs cierre (vig)*, que es lo que realmente mide.
- **Backtest**: listado de cada apuesta disparada (cuota soft vs Pinnacle en ese instante, el `edge_live` que la disparó y su CLV posterior, con el motivo de las que no se pudieron medir), curvas de sensibilidad (umbral, dedup), desglose por book con marathonbet marcado como control interno, e historial de runs registrados.
- **Trayectoria por evento** (evolución de cuotas según se acerca el cierre)
- **Salud de captura** (capturas por día y sport_key)
- **Tabla cruda** `clv_snapshots` con filtros

El dashboard y el CLI llaman a la misma función (`analysis.backtest.run_backtest`), así que no pueden enseñar números distintos para los mismos parámetros.

## Scripts de diagnóstico

```bash
# Verificar créditos restantes (coste 0)
uv run python scripts/check_odds_api_credits.py

# Verificar cobertura de soft books en un target
uv run python scripts/check_soft_book_coverage.py

# Verificación real de Pinnacle en tier gratuito (gasta 1 crédito, pide confirmación)
uv run python scripts/verify_pinnacle.py
```

## Documentación

- [`docs/veredicto-edge-a.md`](docs/veredicto-edge-a.md) — veredicto vigente, sensibilidad y protocolo de la próxima evaluación.
- [`docs/modelo-datos.md`](docs/modelo-datos.md) — las tres tablas, los dos carriles del mart y el grano de `backtest_runs`.
- `CLAUDE.md` — contexto completo del proyecto: terminología (Edge A/B, CLV, sharp/soft), principios de decisión, convenciones técnicas y guardrails.
