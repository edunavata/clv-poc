"""Veredicto y página de Backtest del dashboard.

Dos cosas distintas se comprueban aquí:

1. `verdict()` como función pura: que el estado negativo se llame "no capturable a esta
   cadencia" y no "no hay edge". Con muestreo cada 3h no se puede distinguir un mercado
   eficiente de una ventana que se abre y se cierra entre dos polls, y afirmar lo
   segundo sería una conclusión que los datos no sostienen.
2. Que las páginas rendericen sobre una BD sembrada, y que el número del dashboard sea
   el mismo que da el CLI con los mismos parámetros (comparten run_backtest).
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

from analysis.backtest import run_backtest
from dashboard.transforms import (
    VERDICT_EDGE,
    VERDICT_INCONCLUSIVE,
    VERDICT_NO_BETS,
    VERDICT_NOT_CAPTURABLE,
    verdict,
)
from storage.db import CLV_SNAPSHOTS_SCHEMA, SCHEMA

COMMENCE = datetime(2026, 7, 20, 0, 0)


def _summary(n_bets, n_events, mean_clv, ci_low, ci_high):
    return {
        "n_rows": 1000,
        "n_bets": n_bets,
        "n_events": n_events,
        "mean_clv": mean_clv,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "n_excluded": 0,
    }


def test_verdict_calls_a_negative_interval_not_capturable_not_absent():
    """Nunca "no hay edge": el muestreo grueso no puede descartar una ventana corta."""
    call = verdict(_summary(200, 60, -0.03, -0.05, -0.01), min_events=30)

    assert call["state"] == VERDICT_NOT_CAPTURABLE
    assert "cadencia" in call["headline"]
    assert "no existe" not in call["detail"].lower()


def test_verdict_is_inconclusive_when_the_interval_crosses_zero():
    call = verdict(_summary(200, 60, 0.01, -0.02, 0.04), min_events=30)

    assert call["state"] == VERDICT_INCONCLUSIVE


def test_verdict_reports_edge_only_when_the_whole_interval_is_positive():
    call = verdict(_summary(200, 60, 0.03, 0.01, 0.05), min_events=30)

    assert call["state"] == VERDICT_EDGE


def test_few_events_is_inconclusive_even_with_a_positive_interval():
    """El guard va sobre EVENTOS: 500 apuestas en 3 partidos siguen siendo 3 clusters."""
    call = verdict(_summary(500, 3, 0.04, 0.01, 0.07), min_events=30)

    assert call["state"] == VERDICT_INCONCLUSIVE
    assert "3 eventos" in call["headline"]


def test_no_bets_is_not_a_negative_result():
    call = verdict(_summary(0, 0, None, None, None))

    assert call["state"] == VERDICT_NO_BETS


def _seed_mart_row(con, *, event_id, outcome, hours, edge_live, clv, book="williamhill"):
    con.execute(
        """
        INSERT INTO clv_snapshots (
            sport_key, event_id, home_team, away_team, market, outcome,
            soft_book, commence_time, captured_at, hours_to_commence,
            soft_odds, pinnacle_closing_odds, pinnacle_closing_last_update,
            hours_before_commence, pinnacle_fair_prob, clv,
            is_valid_closing_benchmark, snapshot_role,
            pinnacle_live_odds, pinnacle_live_fair_prob, edge_live
        ) VALUES (
            'soccer_usa_mls', ?, 'Home FC', 'Away FC', 'h2h', ?,
            ?, ?, ?, ?, 2.10, 2.00, ?, 0.1, 0.49, ?, TRUE, 'trajectory',
            2.00, 0.49, ?
        )
        """,
        [
            event_id,
            outcome,
            book,
            COMMENCE,
            COMMENCE - timedelta(hours=hours),
            hours,
            COMMENCE - timedelta(minutes=5),
            clv,
            edge_live,
        ],
    )


@pytest.fixture
def backtest_db(tmp_path):
    """BD con apuestas que disparan la regla y una que no llega al umbral."""
    db = tmp_path / "odds.duckdb"
    con = duckdb.connect(str(db))
    con.execute(SCHEMA)
    con.execute(CLV_SNAPSHOTS_SCHEMA)
    for i in range(4):
        _seed_mart_row(
            con, event_id=f"evt{i}", outcome="Home FC", hours=10, edge_live=0.04, clv=0.03
        )
    _seed_mart_row(
        con, event_id="evt_low", outcome="Home FC", hours=10, edge_live=0.001, clv=0.20
    )
    con.close()
    return str(db)


def _patch_db(db_path, monkeypatch):
    import dashboard.views.common as common

    monkeypatch.setattr(common, "load_config", lambda: SimpleNamespace(db_path=db_path))


def _backtest_script():
    from dashboard.views import backtest

    backtest.render()


def _overview_script():
    from dashboard.views import overview

    overview.render()


def _run_backtest_page(db_path, monkeypatch):
    _patch_db(db_path, monkeypatch)
    return AppTest.from_function(_backtest_script, default_timeout=60).run()


def _run_overview_page(db_path, monkeypatch):
    _patch_db(db_path, monkeypatch)
    return AppTest.from_function(_overview_script, default_timeout=60).run()


def test_backtest_page_renders_the_three_counts(backtest_db, monkeypatch):
    at = _run_backtest_page(backtest_db, monkeypatch)

    assert not at.exception
    labels = [m.label for m in at.metric]
    assert "Snapshots evaluados" in labels
    assert "Apuestas" in labels
    assert "Eventos (N efectivo)" in labels


def test_backtest_page_controls_carry_stable_keys(backtest_db, monkeypatch):
    """Sin key= estable, la primera interacción resetea el control (lección PR#18)."""
    at = _run_backtest_page(backtest_db, monkeypatch)

    assert at.select_slider[0].key == "backtest_threshold"
    assert at.selectbox[0].key == "backtest_dedup"


def test_overview_headline_matches_the_cli_number(backtest_db, monkeypatch):
    """Dashboard y CLI comparten run_backtest, así que no pueden discrepar."""
    con = duckdb.connect(backtest_db, read_only=True)
    mart = con.execute("SELECT * FROM clv_snapshots").fetchdf()
    con.close()

    from config import load_config

    summary = run_backtest(mart, load_config().primary_rule)

    at = _run_overview_page(backtest_db, monkeypatch)

    assert not at.exception
    headline = next(m for m in at.metric if m.label == "CLV medio de las apuestas")
    assert headline.value == f"{summary['mean_clv']:+.2%}"


def test_overview_relabels_the_global_average_as_vig(backtest_db, monkeypatch):
    """La media global no es un resultado de estrategia; el rótulo tiene que decirlo."""
    at = _run_overview_page(backtest_db, monkeypatch)

    labels = [m.label for m in at.metric]
    assert "Margen medio vs cierre (vig)" in labels
    assert "CLV medio global" not in labels


def test_backtest_page_lists_the_individual_bets(backtest_db, monkeypatch):
    """El agregado sin el listado no es auditable: hay que poder ver qué disparó y por qué."""
    at = _run_backtest_page(backtest_db, monkeypatch)

    assert not at.exception
    assert any("una a una" in h.value for h in at.subheader)
    ledger = next(df.value for df in at.dataframe if "estado" in df.value.columns)
    assert len(ledger) == 4
    assert {"soft_odds", "pinnacle_live_odds", "edge_live_%", "clv_%"} <= set(ledger.columns)
