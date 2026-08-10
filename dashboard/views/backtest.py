"""Página Backtest: qué pasa cuando la regla decide, y cuánto depende de sus parámetros.

Aquí se puede mover el umbral y la política de dedup. Eso es sensibilidad, no el
veredicto: el veredicto es el de la regla PRE-REGISTRADA en config.yaml, y vive en la
página Go/No-Go. La distinción importa porque tocar el umbral hasta que el número salga
bonito es exactamente la forma de fabricar un edge que no existe.
"""

from dataclasses import replace

import pandas as pd
import streamlit as st

from analysis.backtest import (
    BET_MEASURABLE,
    DEDUP_POLICIES,
    SWEEP_THRESHOLDS,
    bet_ledger,
    run_backtest,
)
from config import DetectionRule, load_config
from dashboard.charts import sweep_curve
from dashboard.queries import backtest_history, mart_frame
from dashboard.views.common import chart_help, db_connection

SWEEP_HELP = """
Cada punto es un umbral distinto: "solo apuesto si la cuota soft está un X% por encima
de lo que dice Pinnacle en ese mismo instante".

- La línea es el CLV medio de las apuestas que quedan; la banda, su intervalo de
  confianza remuestreando **eventos** (no filas).
- Las barras son cuántas apuestas quedan. **Míralas siempre**: subir el umbral casi
  siempre mejora la línea, pero lo hace quedándose con un puñado de apuestas, y con
  cuatro apuestas cualquier media es ruido.
"""

CONTROL_HELP = """
marathonbet funciona como **control interno**: opera casi como una casa sharp, así que
la hipótesis previa es que la regla dispare poco sobre ella y sin ventaja. Si saliera
igual de "rentable" que las soft de verdad, la señal sería sospechosa: apuntaría a un
problema del cálculo y no a un retraso real de las soft books.
"""


def _sweep_frame(mart: pd.DataFrame, rule: DetectionRule) -> pd.DataFrame:
    """Un run por umbral, todos con el resto de parámetros de la regla intactos."""
    rows = []
    for threshold in SWEEP_THRESHOLDS:
        summary = run_backtest(mart, replace(rule, threshold=threshold))
        rows.append(
            {
                "threshold": threshold,
                "n_bets": summary["n_bets"],
                "n_events": summary["n_events"],
                "mean_clv": summary["mean_clv"],
                "ci_low": summary["ci_low"],
                "ci_high": summary["ci_high"],
            }
        )
    return pd.DataFrame(rows)


def _dedup_frame(mart: pd.DataFrame, rule: DetectionRule) -> pd.DataFrame:
    """Un run por política de dedup: mide cuánto del resultado es contar repetido."""
    rows = []
    for policy in DEDUP_POLICIES:
        summary = run_backtest(mart, replace(rule, dedup_policy=policy))
        rows.append(
            {
                "dedup_policy": policy,
                "n_bets": summary["n_bets"],
                "n_events": summary["n_events"],
                "mean_clv": summary["mean_clv"],
                "ci_low": summary["ci_low"],
                "ci_high": summary["ci_high"],
            }
        )
    return pd.DataFrame(rows)


LEDGER_HELP = """
Cada fila es una apuesta que la regla habría hecho, con la comparación que la disparó:
`soft_odds` es lo que pagaba la casa soft y `pinnacle_live_odds` lo que pagaba Pinnacle
**en ese mismo instante**; `edge_live` es la diferencia contra el fair de-vig, que es lo
único que la regla mira para decidir.

`clv_%` es el desenlace: cuánto batió esa cuota al cierre de Pinnacle. Se conoce
**después**, nunca entra en la decisión.

La columna `estado` dice por qué una apuesta no cuenta para el CLV medio:
- **medible** — tiene cierre válido y entra en el veredicto.
- **pendiente** — el partido aún no se ha jugado. Se espera, no se arregla.
- **sin cierre válido** — el último precio de Pinnacle se capturó demasiado pronto
  (mira `closing_lag_min`), así que no sirve de vara de medir. Eso sí es un fallo de
  captura, y cada una es una observación perdida del N que hace falta.
"""

_LEDGER_PERCENT_COLUMNS = ("edge_live", "clv", "pinnacle_live_fair_prob")


def _ledger_display(ledger: pd.DataFrame) -> pd.DataFrame:
    """Mismo ledger, en porcentaje y redondeado. Se mira en pantalla, no se opera."""
    shown = ledger.assign(
        **{f"{c}_%": (ledger[c] * 100).round(2) for c in _LEDGER_PERCENT_COLUMNS}
    )
    shown["closing_lag_min"] = shown["closing_lag_min"].round(0)
    shown["hours_to_commence"] = shown["hours_to_commence"].round(1)
    return shown.drop(columns=list(_LEDGER_PERCENT_COLUMNS) + ["sport_key", "event_id"])


def render() -> None:
    st.title("Backtest de la regla")
    st.caption(
        "Exploración de sensibilidad. El veredicto del POC es el de la regla "
        "pre-registrada en config.yaml y está en la página Go / No-Go."
    )

    config = load_config()
    rule = config.primary_rule

    with db_connection() as con:
        mart = mart_frame(con)
        history = backtest_history(con)

    if mart.empty:
        st.info("clv_snapshots está vacía. Ejecuta `uv run python -m analysis.report`.")
        return

    c1, c2 = st.columns(2)
    threshold = c1.select_slider(
        "Umbral de edge_live",
        options=list(SWEEP_THRESHOLDS),
        value=rule.threshold if rule.threshold in SWEEP_THRESHOLDS else SWEEP_THRESHOLDS[2],
        format_func=lambda v: f"{v:.1%}",
        key="backtest_threshold",
    )
    dedup = c2.selectbox(
        "Política de dedup",
        options=list(DEDUP_POLICIES),
        index=0,
        key="backtest_dedup",
        help="Cuántas veces cuenta como apuesta una misma selección que dispara en polls seguidos.",
    )

    current = replace(rule, threshold=threshold, dedup_policy=dedup)
    summary = run_backtest(mart, current)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Snapshots evaluados", f"{summary['n_rows']:,}")
    m2.metric("Apuestas", summary["n_bets"])
    m3.metric("Eventos (N efectivo)", summary["n_events"])
    m4.metric(
        "CLV medio",
        "n/d" if summary["mean_clv"] is None else f"{summary['mean_clv']:+.2%}",
    )
    if summary["n_excluded"]:
        st.caption(
            f"{summary['n_excluded']} apuestas disparadas quedaron fuera del CLV por no "
            "tener cierre de Pinnacle válido. Se cuentan aquí en vez de descartarse en "
            "silencio: ocultarlas sesgaría el resultado hacia los eventos bien capturados."
        )

    st.subheader("Las apuestas, una a una")
    ledger = bet_ledger(mart, current)
    if ledger.empty:
        st.info("La regla no dispara con estos parámetros.")
    else:
        solo_medibles = st.checkbox(
            "Solo las medibles",
            value=False,
            key="backtest_ledger_solo_medibles",
            help="Las no medibles no entran en el CLV, pero explican de dónde sale el N.",
        )
        shown = ledger[ledger["estado"] == BET_MEASURABLE] if solo_medibles else ledger
        st.dataframe(_ledger_display(shown), width="stretch", hide_index=True)
    chart_help(LEDGER_HELP)

    st.subheader("Sensibilidad al umbral")
    st.altair_chart(sweep_curve(_sweep_frame(mart, rule)), width="stretch")
    chart_help(SWEEP_HELP)

    st.subheader("Sensibilidad a la política de dedup")
    st.caption(
        "Si el resultado solo aguanta con all_rows, lo que se está midiendo es el mismo "
        "movimiento contado muchas veces, no muchas oportunidades."
    )
    st.dataframe(_dedup_frame(mart, rule), width="stretch", hide_index=True)

    st.subheader("Por soft book")
    by_book = pd.DataFrame(summary["by_book"])
    if by_book.empty:
        st.info("La regla no dispara con estos parámetros.")
    else:
        by_book["rol"] = by_book["soft_book"].map(
            lambda b: "control (casi-sharp)" if b == "marathonbet" else "soft"
        )
        st.dataframe(by_book, width="stretch", hide_index=True)
    chart_help(CONTROL_HELP)

    st.subheader("Historial de runs registrados")
    if history.empty:
        st.info("Sin runs registrados. Ejecuta `uv run python -m analysis.backtest`.")
    else:
        st.dataframe(history, width="stretch", hide_index=True)
