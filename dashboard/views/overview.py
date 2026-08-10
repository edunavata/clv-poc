"""Página Go/No-Go: la decisión del POC en una pantalla.

El titular es el CLV medio de las apuestas que dispara la regla PRE-REGISTRADA, con su
intervalo remuestreando eventos. Lo que hay debajo es contexto: la media global de todos
los snapshots NO es un resultado de estrategia, es el margen que cobran las soft books
(promediar todos los outcomes equivale a apostar a todos los lados y pagar el vig).
"""

import streamlit as st

from analysis.backtest import run_backtest
from config import load_config
from dashboard.charts import (
    clv_by_book_bar,
    clv_by_sport,
    clv_distribution,
    clv_vs_horizon,
    sample_growth_line,
)
from dashboard.queries import (
    clv_stats_by_book,
    clv_stats_by_sport_book,
    clv_values,
    kpi_summary,
    mart_frame,
    sample_growth,
)
from dashboard.transforms import (
    SAMPLE_TARGET,
    VERDICT_EDGE,
    VERDICT_NOT_CAPTURABLE,
    book_stats_frame,
    bucket_hours,
    clv_box_stats,
    clv_histogram,
    verdict,
)
from dashboard.views.common import chart_help, db_connection

SNAPSHOT_VS_BET_HELP = """
Un snapshot es una **observación** (un precio visto en un momento). Una apuesta es una
**decisión** (poner dinero en ese precio). No son lo mismo, y confundirlos es el error
que hacía parecer que aquí no había nada.

Si promedias el CLV de todos los snapshots, estás promediando todos los resultados de
todos los partidos a la vez: eso equivale a apostar a local, empate y visitante en cada
partido, y ahí siempre pierdes el margen de la casa (~7%). Ese −7% no mide si hay
ventaja, mide cuánto cobra la casa.

Lo que sí mide ventaja: fijar una **regla** que solo apuesta en ciertos momentos, y
mirar el CLV **solo de esas apuestas**.
"""

BAR_HELP = """
Cada barra es una casa de apuestas soft. La altura dice, en promedio, cuánto
mejor o peor eran sus precios comparados con el cierre de Pinnacle (el "precio
correcto" de referencia).

- Barra que baja de la línea 0 = precios **peores** que el cierre (lo normal).
- Barra que sube de 0 = precios **mejores** que el cierre = ventaja explotable.
- La rayita vertical negra es el **margen de error** (intervalo de confianza
  95%): el valor real está casi seguro dentro de ese rango. Si la rayita cruza
  el 0, aún no se puede afirmar nada con esa casa.
"""

DIST_HELP = """
Arriba: cada caja resume TODOS los CLV de una casa, no solo su media. La línea
negra del centro es el valor típico (mediana); la caja cubre la mitad central de
los casos; los bigotes llegan hasta el caso más extremo que aún no es raro.

Abajo: cuántos snapshots caen en cada rango de CLV. Las barras a la derecha
del 0% son capturas que batieron al cierre.

**Por qué importa**: una media negativa puede esconder una minoría de capturas
muy buenas (cola derecha). Si toda la masa está a la izquierda del 0, no hay
nada que rascar.
"""

HORIZON_HELP = """
Lo mismo que el gráfico de barras, pero separado por **cuántas horas faltaban
para el partido** cuando se capturó el precio.

- Cada grupo del eje horizontal es una franja: "0-1h" = capturas en la última
  hora, "24h+" = capturas con más de un día de antelación.
- **Qué buscar**: si alguna franja tiene puntos por encima de 0 con su margen
  de error también por encima, esa sería LA ventana donde apostar.
"""

SPORT_HELP = """
El mismo CLV medio, separado por competición. Se separan porque no son
comparables: un partido de fútbol tiene 3 resultados posibles y uno de béisbol
2, y eso cambia cómo se calculan las probabilidades.

También delata si un resultado global viene dominado por un solo deporte con
muchos datos (mira la 'n' en el tooltip de cada barra).
"""

GROWTH_HELP = """
Cuántos CLV medibles llevamos acumulados día a día. La línea discontinua es la
meta de 100: por debajo de eso, cualquier conclusión es prematura por pura
falta de datos. La pendiente dice a qué ritmo crece la evidencia.
"""


def render() -> None:
    st.title("Go / No-Go CLV")
    st.caption(
        "El veredicto es el CLV medio de las apuestas que dispara la regla pre-registrada "
        "en config.yaml, medido contra el cierre de Pinnacle. La regla decide mirando solo "
        "el instante de apostar; el cierre se une después, para medir."
    )

    rule = load_config().primary_rule

    with db_connection() as con:
        mart = mart_frame(con)
        kpis = kpi_summary(con)
        stats = clv_stats_by_book(con)
        values = clv_values(con)
        sport_stats = clv_stats_by_sport_book(con)
        growth = sample_growth(con)

    n_valid = int(kpis["n_valid"])
    if n_valid == 0:
        st.info("Todavía no hay CLVs con benchmark de cierre válido en clv_snapshots.")
        return

    summary = run_backtest(mart, rule)
    call = verdict(summary)

    st.subheader(f"Regla `{rule.version}`: {call['headline']}")
    if call["state"] == VERDICT_EDGE:
        st.success(call["detail"])
    elif call["state"] == VERDICT_NOT_CAPTURABLE:
        st.error(call["detail"])
    else:
        st.warning(call["detail"])

    b1, b2, b3, b4 = st.columns(4)
    b1.metric(
        "CLV medio de las apuestas",
        "n/d" if summary["mean_clv"] is None else f"{summary['mean_clv']:+.2%}",
    )
    b2.metric(
        "IC95 (bootstrap por evento)",
        "n/d" if summary["ci_low"] is None else f"{summary['ci_low']:+.1%} … {summary['ci_high']:+.1%}",
    )
    b3.metric("Apuestas", summary["n_bets"], help="Tras dedup: una selección cuenta una vez.")
    b4.metric(
        "Eventos (N efectivo)",
        summary["n_events"],
        help="La estadística remuestrea eventos, no filas: las apuestas del mismo partido "
        "no son observaciones independientes.",
    )
    st.caption(
        f"Umbral {rule.threshold:.1%} · dedup {rule.dedup_policy} · "
        f"apostable hasta {rule.min_minutes_to_commence:.0f} min antes del kickoff · "
        f"{summary['n_rows']:,} snapshots evaluados · "
        f"{summary['n_excluded']} apuestas sin cierre medible (excluidas y contadas)."
    )
    chart_help(SNAPSHOT_VS_BET_HELP)

    st.divider()
    st.subheader("Contexto: qué cobran las soft books")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "CLVs válidos",
        n_valid,
        delta=f"{n_valid - SAMPLE_TARGET:+d} vs meta {SAMPLE_TARGET}",
        delta_color="normal" if n_valid >= SAMPLE_TARGET else "inverse",
    )
    c2.metric(
        "Margen medio vs cierre (vig)",
        f"{kpis['avg_clv']:+.2%}",
        help="Media de TODOS los snapshots. No es un resultado de estrategia: es el "
        "margen que cobran las soft books, y es la línea base que la regla debe batir.",
    )
    c3.metric("Hit-rate global (CLV > 0)", f"{kpis['hit_rate']:.0%}")
    c4.metric("Días capturando", int(kpis["days_capturing"]))
    c5.metric("Eventos con benchmark", int(kpis["n_events"]))

    st.subheader("CLV medio por soft book (CI 95%)")
    st.altair_chart(clv_by_book_bar(book_stats_frame(stats)), width="stretch")
    chart_help(BAR_HELP)
    st.dataframe(
        book_stats_frame(stats),
        width="stretch",
        hide_index=True,
        column_config={
            "soft_book": "book",
            "n": st.column_config.NumberColumn("n"),
            "avg_clv": st.column_config.NumberColumn("CLV medio", format="percent"),
            "std_clv": st.column_config.NumberColumn("std", format="%.3f"),
            "hit_rate": st.column_config.NumberColumn("hit-rate", format="percent"),
            "median_clv": st.column_config.NumberColumn("mediana", format="percent"),
            "stderr": None,
            "ci_low": st.column_config.NumberColumn("CI95 inf", format="percent"),
            "ci_high": st.column_config.NumberColumn("CI95 sup", format="percent"),
        },
    )

    st.subheader("Distribución de CLV")
    st.caption("La media puede ocultar una cola positiva explotable (o al revés).")
    st.altair_chart(
        clv_distribution(clv_box_stats(values), clv_histogram(values)), width="stretch"
    )
    chart_help(DIST_HELP)

    st.subheader("CLV por horizonte al kickoff")
    st.caption("¿A qué distancia del cierre aparece el edge, si existe?")
    st.altair_chart(clv_vs_horizon(bucket_hours(values)), width="stretch")
    chart_help(HORIZON_HELP)

    st.subheader("CLV por deporte")
    st.altair_chart(clv_by_sport(sport_stats), width="content")
    chart_help(SPORT_HELP)

    st.subheader("Crecimiento de la muestra")
    st.altair_chart(sample_growth_line(growth, SAMPLE_TARGET), width="stretch")
    chart_help(GROWTH_HELP)
