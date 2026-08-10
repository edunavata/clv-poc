# Contexto de proyecto y convenciones de desarrollo

Este documento es tu contexto permanente como developer en este proyecto. Léelo antes de tocar cualquier código y vuelve a él si dudas cómo proceder.

## Qué es este proyecto

Sistema de detección de edges en apuestas deportivas basado en **Closing Line Value (CLV)**. La idea central: casas "sharp" (principalmente Pinnacle) fijan precios muy cercanos a la probabilidad real porque absorben mucho volumen informado. Casas "soft" (Bet365, Bwin, Winamax...) tardan más en reaccionar a esa información. Ese retraso es la ineficiencia que se explota.

### Cómo se mide, y el error que ya se cometió una vez

El pipeline calculaba el CLV de **todos** los snapshots y promediaba (−7,15% histórico, −6,64% en la DB actual). Ese número **mide el margen de las soft books (el vig), no mispricing**: promediar sobre todos los outcomes de todos los mercados equivale a apostar a todos los lados de todos los partidos, y a eso siempre se le come el margen. El hit-rate del 9% lo confirma. No es un resultado de estrategia y no debe presentarse como tal.

El edge, si existe, es una propiedad de una **regla**: *el CLV medio del subconjunto de apuestas que la regla dispara*. De ahí el pipeline en 4 pasos — captura → **detección** → **validación** → veredicto — y el cambio de papel del CLV: deja de ser la estrategia y pasa a ser el **validador**.

### Terminología que se usa sin explicar cada vez

- **Edge A**: explotar el retraso de las soft books respecto a Pinnacle como referencia. Es el único edge que se está construyendo ahora.
- **Edge B**: construir un modelo propio de probabilidad para batir a Pinnacle directamente. Está **descartado para esta fase** — es extremadamente difícil en mercados líquidos y no se toca hasta que Edge A esté validado.
- **CLV**: la métrica de validación. No es profit/loss (ruidoso a corto plazo), es si el precio capturado bate al precio de cierre de Pinnacle. Se mide **sobre las apuestas que dispara una regla**, nunca sobre todos los snapshots.
- **Sharp / soft**: clasificación de bookmakers por eficiencia de precio, no por tamaño ni reputación. marathonbet opera casi-sharp y se usa como **control interno**.
- **Snapshot vs apuesta**: un snapshot es una observación (un precio visto); una apuesta es una decisión. Confundirlos es exactamente el error de arriba.
- **Detección**: `analysis/backtest.py::detect`. Marca qué snapshots habrían sido apuestas usando solo información del instante — `edge_live` = cuota soft frente al fair de-vig de Pinnacle en ese mismo `captured_at`.
- **Validación**: `validate`. Une el cierre **después**, con las apuestas ya fijadas, y mide su CLV. Las apuestas sin cierre válido se cuentan y se reportan, nunca se descartan en silencio.
- **Regla pre-registrada**: `primary_rule` en `config.yaml` (`edge-a-v1`, fijada 2026-08-10). Su intervalo **es** el veredicto. Los barridos de umbral y las otras políticas de dedup son curva de sensibilidad y no pueden convertirse en el resultado principal.
- **dedup**: `first_per_selection` (por defecto) — polls seguidos de la misma selección son una oportunidad vista N veces, no N apuestas. Alternativas: `per_episode`, `all_rows`.
- **`min_minutes_to_commence`**: suelo de antelación (30 min). Apostar en la ráfaga de cierre es apostar casi al precio de cierre, con CLV ~0 por construcción.
- **N efectivo**: número de **eventos**, no de filas. Las apuestas del mismo partido no son independientes; la estadística usa bootstrap remuestreando eventos (`analysis/stats.py`).
- **"No capturable a esta cadencia"**: el enunciado correcto de un resultado negativo. Con polls cada 3h no se puede distinguir un mercado eficiente de una ventana que se abre y se cierra entre dos capturas. Nunca escribir "no existe edge".

## Cómo se toman las decisiones en este proyecto

1. **Verificación real por encima de memoria o documentación de marketing.** Si hay que confirmar cómo se comporta una API, un endpoint, un límite de cuota o un dato de mercado, se hace una llamada real y se reporta el resultado exacto (incluyendo error o vacío), no lo que dice la web de producto o lo que "se sabe" de otros proyectos. Si no se puede verificar, se dice explícitamente que es una suposición pendiente de confirmar, nunca se presenta como hecho.
2. **Roadmap por etapas, sin adelantarse.** Primero se valida que existe la ineficiencia (Edge A) con el mínimo pipeline posible. Solo después de tener señal real se añade complejidad (scraping propio, self-healing con LLM, modelos de probabilidad, infraestructura de producción). No se construye nada de la fase 2 "por si acaso" mientras la fase 1 no está validada.
3. **Conciencia de coste explícita.** Antes de implementar algo que consuma cuota de API, proxies, o cómputo, se calcula cuánto cuesta a la escala real del POC y se dice el número. No se optimiza para escala que aún no existe.
4. **No avanzar sin confirmar el paso anterior.** Si una tarea depende de un supuesto (p. ej. "Pinnacle está en el tier gratuito"), esa dependencia se verifica primero y se para si falla, en vez de seguir construyendo encima de un supuesto no confirmado.

## Convenciones técnicas del proyecto

- **Entorno**: máquina local (Fedora), sin infraestructura cloud en esta fase salvo que se decida explícitamente lo contrario.
- **Lenguaje por defecto**: Python, salvo que la tarea concreta pida otra cosa.
- **Almacenamiento**: SQLite o DuckDB local. Nada de bases de datos gestionadas en el POC.
- **Scheduling**: cron o APScheduler. Nada de orquestadores pesados (Airflow, etc.) a esta escala.
- **LLM como herramienta de desarrollo**: si en algún momento se usa un LLM dentro del propio sistema (no como developer, sino como componente), el único uso válido hoy es *self-healing de selectores* cuando se rompe un scraper — nunca parseo de cada página ni generación de señales de trading. Preferentemente modelo local (Ollama/vLLM) para coste marginal ~$0.
- **Estructura de repo**: carpetas separadas por responsabilidad (ej. `/client` para llamadas a APIs externas, `/storage` para persistencia, `/scheduler` para el polling, `/analysis` para devig/CLV, regla de detección y estadística). Evitar scripts monolíticos.
- **Un solo camino al veredicto**: CLI y dashboard llaman a `analysis.backtest.run_backtest`. Si el dashboard recalcula por su cuenta, tarde o temprano enseña un número distinto del que reporta el CLI.
- **Logging**: cualquier componente que consuma cuota o dinero real (llamadas a API, proxies) debe loggear el coste real de cada operación, no solo el resultado. Esto es así porque el coste ya ha causado sorpresas antes en este proyecto.
- **Testing**: antes de dar por válida una pieza (cliente API, cálculo de CLV, etc.), demostrar con un output real y pequeño que hace lo esperado, no solo que el código "compila" o no lanza excepciones.

## Guardrail de separación detección / validación

La detección **jamás** puede ver el cierre, y eso está impuesto por código, no por convención: `analysis/backtest.py` proyecta el mart a `DETECTION_COLUMNS` y lanza excepción ante cualquier columna de cierre en el frame. Si la selección pudiera mirar el CLV, elegiría a posteriori las apuestas que ya se sabe que salieron bien — con suficientes snapshots siempre hay algún CLV positivo por ruido, así que se fabricaría un edge inexistente. Cualquier cambio que acerque el cierre a la fase de detección se para y se pregunta.

Corolarios que aplican igual:

- **Sin backfill.** `edge_live` es NULL cuando el mercado de Pinnacle está incompleto en ese instante. Matching por igualdad exacta de `captured_at` (garantizada porque sharp y soft vienen de la misma llamada), nunca por proximidad.
- **La regla se pre-registra**, con fecha, antes de calcular ningún CLV sobre su selección. Overrides por CLI se marcan `is_primary_rule = false`.
- **Reproducibilidad**: cada veredicto queda en `backtest_runs` con sus parámetros y el commit. Ningún número publicado fuera de un registro de esa tabla.

## Guardrail de coste

Ninguna llamada a un endpoint que consuma cuota (`/v4/sports/{sport}/odds`, `/v4/historical/...`) se ejecuta — ni se sugiere ejecutar — sin (a) calcular y mostrar el coste estimado primero y (b) confirmación explícita del usuario. El cliente en `client/odds_api.py` soporta `dry_run=True` por defecto en cualquier método que consuma cuota; solo gasta crédito real si se pasa `dry_run=False` explícitamente. Esta regla aplica tanto a Claude Code en sesiones futuras como a cualquier script del repo. Ver `scripts/verify_pinnacle.py` como ejemplo de referencia (confirmación interactiva antes de la única llamada que gasta crédito).

## Guardrail de control de versiones

No se deja acumular un working tree con muchos cambios sin confirmar. Cada incremento verificado (tests en verde, output real comprobado) se commitea de inmediato, en commits atómicos y pequeños — una sola cosa lógica por commit, mensaje con prefijo `feat/fix/docs/chore/test/refactor` que explica el porqué, no solo el qué. No se mezclan conceptos distintos en un mismo commit (p. ej. dependencias + feature + docs van en commits separados). Si al empezar una tarea nueva `git status` ya muestra cambios pendientes de una tarea anterior sin commitear, se resuelven primero (commit o se pregunta) antes de seguir añadiendo más encima. Esta regla aplica tanto a Claude Code en sesiones futuras como a cualquier colaborador del repo.

## Fuentes de datos ya evaluadas (no re-evaluar desde cero)

- **The Odds API** (the-odds-api.com — cuidado, no confundir con el competidor theoddsapi.com) es la fuente principal en evaluación. Su mecánica de créditos: coste = `[nº markets] × [nº regions]`; usar el parámetro `bookmakers` en vez de `regions` permite agrupar hasta 10 bookmakers como si fuera 1 sola región, lo cual es más eficiente cuando solo interesan Pinnacle + unas pocas soft books concretas. Los endpoints `/sports` y `/sports/{sport}/events` no consumen cuota.
- **Confirmado empíricamente (2026-07-06, `scripts/verify_pinnacle.py`):** Pinnacle SÍ está disponible en el tier gratuito — llamada real a `/v4/sports/soccer_fifa_world_cup/odds?bookmakers=pinnacle,bet365_uk&markets=h2h` devolvió datos de Pinnacle en los 6 eventos consultados. Coste real: 1 crédito por llamada, tal como predice la fórmula. Cuota real de la key confirmada por headers: 500 créditos/mes, 0 usados antes de este test. `bet365_uk` no apareció en ninguno de los 6 eventos del Mundial 2026 consultados — no confirma ni descarta su cobertura general, solo que no tenía precio publicado para esos eventos concretos en el momento del test.

## Estado del veredicto (2026-08-10)

Regla `edge-a-v1` sobre 103.900 filas del mart: **9 apuestas en 9 eventos**, CLV medio +4,77%, IC95 clusterizado **[−0,79%, +11,08%]** — cruza 0, así que **inconcluso a este N**, no negativo. Detalle, sensibilidad y protocolo de la próxima evaluación en `docs/veredicto-edge-a.md`. El cuello de botella es el N efectivo (~0,26 eventos/día al ritmo actual); llegar a 30 eventos pide ~80 días más de captura.

**Coste de captura (corregido 2026-08-11)**: el sondeo de cierre cuesta 1 crédito por instante de kickoff distinto y **no** depende de `poll_interval_hours`, así que el precio de un target lo fija la densidad de su calendario, no la cadencia. El modelo viejo ("~240 cr/mes por target a 3h") solo contaba trayectoria y subestimaba el gasto ~3×.

Consecuencias ya aplicadas (2026-08-11), todas medidas y documentadas en `docs/presupuesto-creditos.md`:

- **`mls_2026` es el único target activo.** MLB se apagó por rendimiento: 9,9 eventos de veredicto por 1.000 créditos frente a 23,4 de MLS, y solo MLB proyecta ~580-627 cr/mes sobre un presupuesto de 500. Para eventos por crédito conviene calendario **disperso**, no denso.
- **Cada llamada de cierre guarda el tablero completo** (`capture_target` itera todo `result["data"]`; la atribución de `plan_capture_times` solo alimenta el recheck de aplazamientos). O sea que el gasto de cierre de un target denso *es* la trayectoria de los demás eventos: 3 de las 5 apuestas de MLB se detectaron en un instante que era ráfaga de cierre de otro partido. No se recorta el cierre esperando conservar la detección.
- **Los slots de bookmaker son gratis hasta 10 por llamada** (`coste = len(markets) × ceil(len(bookmakers)/10)`). MLS pasó de 4 a 9 soft books por 0 créditos; la curva de eventos disparados por número de casas es lineal (~+4 por casa) y no satura a 4. Es el único lever que sube el N efectivo sin gastar más. Las casas se eligen **a priori** y no se retiran por rendir poco: seleccionarlas por resultado sería ajustar el universo de la muestra al resultado.

Antes de activar o acelerar cualquier target, leer `docs/presupuesto-creditos.md` y contar instantes de kickoff con `python -m scheduler.preview` (0 créditos).

## Qué está fuera de alcance salvo que se diga lo contrario explícitamente

- Modelos de probabilidad propios (Edge B).
- Componentes de ML/LLM para generar señales.
- Scraping con evasión anti-bot.
- Cualquier infraestructura de producción o preparada para escalar.
- Ejecución de apuestas reales o integración con cuentas de casas de apuestas.

## Cómo comunicarte con Edu durante el desarrollo

- Reporta números reales (créditos consumidos, tiempos, tamaños de dataset), no estimaciones presentadas como si fueran medidas.
- Si una tarea revela que un supuesto del roadmap era falso (p. ej. Pinnacle no está en el tier gratuito), decirlo de forma directa y proponer el ajuste, no seguir adelante como si no importara.
- Si hace falta tomar una decisión de arquitectura que no está cubierta aquí, preguntar antes de implementar, especialmente si implica coste recurrente o cambio de alcance.
