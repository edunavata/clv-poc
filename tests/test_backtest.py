import json
from datetime import datetime, timedelta

import pandas as pd
import pytest

from analysis.backtest import (
    BET_MEASURABLE,
    BET_NO_CLOSE,
    BET_PENDING,
    DETECTION_COLUMNS,
    bet_ledger,
    detect,
    detection_frame,
    run_backtest,
    run_record,
    validate,
)
from config import DetectionRule

COMMENCE = datetime(2026, 7, 10, 20, 0, 0)

RULE = DetectionRule(
    version="test-v1",
    threshold=0.02,
    dedup_policy="first_per_selection",
    min_minutes_to_commence=30,
)


def _mart_row(
    hours,
    edge_live=0.03,
    clv=0.01,
    outcome="Team A",
    soft_book="williamhill",
    event_id="evt1",
    valid=True,
    sport_key="soccer_usa_mls",
):
    """Una fila del mart tal como la deja el ETL: ambos carriles presentes."""
    return {
        "sport_key": sport_key,
        "event_id": event_id,
        "home_team": "Team A",
        "away_team": "Team B",
        "market": "h2h",
        "outcome": outcome,
        "soft_book": soft_book,
        "commence_time": COMMENCE,
        "captured_at": COMMENCE - timedelta(hours=hours),
        "hours_to_commence": hours,
        "soft_odds": 2.10,
        "pinnacle_closing_odds": 1.95,
        "pinnacle_closing_last_update": COMMENCE - timedelta(minutes=5),
        "hours_before_commence": 0.1,
        "pinnacle_fair_prob": 0.49,
        "clv": clv if valid else None,
        "is_valid_closing_benchmark": valid,
        "snapshot_role": "trajectory",
        "pinnacle_live_odds": 2.00,
        "pinnacle_live_fair_prob": 0.49,
        "edge_live": edge_live,
    }


def _mart(rows):
    return pd.DataFrame(rows)


# --- Separación estructural: la detección no puede ni ver el cierre ---


def test_detection_frame_drops_every_closing_column():
    frame = detection_frame(_mart([_mart_row(5)]))

    assert set(frame.columns) == set(DETECTION_COLUMNS)
    for leaked in ("clv", "pinnacle_closing_odds", "pinnacle_fair_prob"):
        assert leaked not in frame.columns


def test_detect_refuses_a_frame_carrying_closing_information():
    """La ceguera al cierre tiene que ser estructural, no una convención: si alguien
    pasa el mart entero por error, seleccionar con el CLV delante sería circular y el
    resultado parecería un edge sin serlo."""
    contaminated = detection_frame(_mart([_mart_row(5)]))
    contaminated["clv"] = 0.05

    with pytest.raises(ValueError, match="clv"):
        detect(contaminated, RULE)


def test_detect_accepts_the_projected_frame():
    bets = detect(detection_frame(_mart([_mart_row(5)])), RULE)

    assert len(bets) == 1


# --- Criterio de disparo ---


def test_only_rows_above_threshold_trigger():
    frame = detection_frame(
        _mart(
            [
                _mart_row(5, edge_live=0.03, outcome="Team A"),
                _mart_row(5, edge_live=0.01, outcome="Team B"),
                _mart_row(5, edge_live=-0.07, outcome="Draw"),
            ]
        )
    )

    bets = detect(frame, RULE)

    assert list(bets["outcome"]) == ["Team A"]


def test_rows_without_live_pinnacle_never_trigger():
    """Sin fair del instante no hay decisión posible; un NaN no puede colarse como
    disparo ni como no-disparo silencioso."""
    frame = detection_frame(_mart([_mart_row(5, edge_live=None)]))

    assert len(detect(frame, RULE)) == 0


def test_closing_burst_is_excluded_by_lead_time_floor():
    """Las capturas de la ráfaga final se apuestan casi al precio de cierre: su CLV es
    ~0 por construcción y solo diluiría la media."""
    frame = detection_frame(
        _mart([_mart_row(5, outcome="Team A"), _mart_row(2 / 60, outcome="Team B")])
    )

    bets = detect(frame, RULE)

    assert list(bets["outcome"]) == ["Team A"]


# --- Dedup: un snapshot es una observación, no una apuesta ---


def _repeated_selection():
    """La misma selección por encima del umbral en tres polls seguidos, con un cuarto
    poll en medio por debajo (la ventana se cierra y se vuelve a abrir)."""
    return _mart(
        [
            _mart_row(6, edge_live=0.03),
            _mart_row(5, edge_live=0.04),
            _mart_row(4, edge_live=-0.05),
            _mart_row(3, edge_live=0.06),
        ]
    )


def test_first_per_selection_counts_one_bet():
    bets = detect(detection_frame(_repeated_selection()), RULE)

    assert len(bets) == 1
    assert bets.iloc[0]["hours_to_commence"] == 6


def test_per_episode_counts_one_bet_per_continuous_run():
    rule = DetectionRule(**{**RULE.__dict__, "dedup_policy": "per_episode"})

    bets = detect(detection_frame(_repeated_selection()), rule)

    assert sorted(bets["hours_to_commence"]) == [3, 6]


def test_all_rows_keeps_every_trigger():
    rule = DetectionRule(**{**RULE.__dict__, "dedup_policy": "all_rows"})

    bets = detect(detection_frame(_repeated_selection()), rule)

    assert len(bets) == 3


def test_dedup_does_not_merge_different_books_or_outcomes():
    frame = detection_frame(
        _mart(
            [
                _mart_row(6, soft_book="williamhill", outcome="Team A"),
                _mart_row(6, soft_book="betvictor", outcome="Team A"),
                _mart_row(6, soft_book="williamhill", outcome="Team B"),
            ]
        )
    )

    assert len(detect(frame, RULE)) == 3


# --- Filtros de la regla ---


def test_rule_can_restrict_books_and_sports():
    rule = DetectionRule(
        **{**RULE.__dict__, "books": ["williamhill"], "sports": ["soccer_usa_mls"]}
    )
    frame = detection_frame(
        _mart(
            [
                _mart_row(5, soft_book="williamhill"),
                _mart_row(5, soft_book="marathonbet"),
                _mart_row(5, soft_book="williamhill", sport_key="baseball_mlb"),
            ]
        )
    )

    bets = detect(frame, rule)

    assert len(bets) == 1
    assert bets.iloc[0]["soft_book"] == "williamhill"


# --- Validación: el cierre entra DESPUÉS, y solo para medir ---


def test_validate_attaches_clv_of_the_detected_rows():
    mart = _mart([_mart_row(5, edge_live=0.03, clv=0.04), _mart_row(5, edge_live=-0.05, outcome="Team B")])
    bets = detect(detection_frame(mart), RULE)

    validated, excluded = validate(bets, mart)

    assert len(validated) == 1
    assert validated.iloc[0]["clv"] == 0.04
    assert excluded == 0


def test_validate_reports_bets_without_a_valid_closing_benchmark():
    """Una apuesta sin cierre válido no se puede medir. Se excluye del CLV, pero el
    recuento se devuelve: descartar en silencio inflaría el resultado."""
    mart = _mart(
        [
            _mart_row(5, edge_live=0.03, event_id="evt1", clv=0.04),
            _mart_row(5, edge_live=0.03, event_id="evt2", valid=True, clv=None),
        ]
    )
    bets = detect(detection_frame(mart), RULE)

    validated, excluded = validate(bets, mart)

    assert len(validated) == 1
    assert excluded == 1


def test_validate_does_not_invent_rows():
    mart = _mart([_mart_row(5, edge_live=0.03)])
    bets = detect(detection_frame(mart), RULE)

    validated, _ = validate(bets, mart)

    assert len(validated) <= len(bets)


def test_detect_handles_a_frame_where_no_row_has_live_pinnacle():
    """Con todos los edge_live nulos pandas infiere dtype object y la comparación
    revienta si no se fuerza a numérico. Caso real: un deporte cuyo Pinnacle llega
    siempre más tarde que las soft."""
    frame = detection_frame(_mart([_mart_row(5, edge_live=None), _mart_row(4, edge_live=None)]))

    assert len(detect(frame, RULE)) == 0


def test_detect_on_an_empty_frame_returns_no_bets():
    frame = detection_frame(_mart([_mart_row(5)])).iloc[:0]

    bets = detect(frame, RULE)

    assert len(bets) == 0
    assert list(bets.columns) == DETECTION_COLUMNS


def test_validate_on_no_bets_returns_empty_without_exploding():
    mart = _mart([_mart_row(5, edge_live=-0.05)])
    bets = detect(detection_frame(mart), RULE)

    validated, excluded = validate(bets, mart)

    assert len(validated) == 0
    assert excluded == 0


# --- Ciclo completo y registro del veredicto ---


def test_run_backtest_reports_the_three_counts_separately():
    """n_rows, n_bets y n_events son cosas distintas; confundirlos es el error original."""
    mart = _mart(
        [
            _mart_row(10, event_id="evt1", clv=0.02),
            _mart_row(8, event_id="evt1", clv=0.02),  # misma selección: dedup la funde
            _mart_row(10, event_id="evt2", clv=0.04),
            _mart_row(10, event_id="evt3", edge_live=0.001),  # no dispara
        ]
    )

    summary = run_backtest(mart, RULE)

    assert summary["n_rows"] == 4
    assert summary["n_bets"] == 2
    assert summary["n_events"] == 2


def test_run_backtest_counts_bets_without_a_measurable_close():
    """Descartarlas en silencio sesgaría el CLV hacia los eventos bien capturados."""
    mart = _mart(
        [
            _mart_row(10, event_id="evt1", clv=0.02),
            _mart_row(10, event_id="evt2", valid=False),
        ]
    )

    summary = run_backtest(mart, RULE)

    assert summary["n_bets"] == 1
    assert summary["n_excluded"] == 1


def test_run_record_serializes_the_rule_so_the_verdict_is_re_derivable():
    mart = _mart([_mart_row(10, clv=0.02)])
    summary = run_backtest(mart, RULE)

    record = run_record(RULE, summary, is_primary=True)

    assert record["rule_version"] == "test-v1"
    assert json.loads(record["rule_params"])["threshold"] == 0.02
    assert record["is_primary_rule"] is True
    assert json.loads(record["by_book"])[0]["soft_book"] == "williamhill"


# --- Ledger: qué apuestas disparó la regla, por qué, y en qué acabaron ---


def test_ledger_keeps_every_triggered_bet_including_the_unmeasurable_ones():
    """El veredicto solo puede promediar las medibles, pero auditar la regla exige ver
    también las que se perdieron: un N pequeño por gaps de captura se arregla capturando
    mejor, uno por falta de disparos no."""
    mart = _mart(
        [
            _mart_row(5, edge_live=0.03, event_id="evt1", clv=0.04),
            _mart_row(10, edge_live=0.03, event_id="evt2", valid=False),
            _mart_row(5, edge_live=0.001, event_id="evt3"),
        ]
    )

    ledger = bet_ledger(mart, RULE)

    assert len(ledger) == 2
    # Orden cronológico por captured_at: evt2 se capturó a T-10h, evt1 a T-5h.
    assert list(ledger["event_id"]) == ["evt2", "evt1"]
    assert list(ledger["estado"]) == [BET_NO_CLOSE, BET_MEASURABLE]


def test_ledger_separates_a_pending_event_from_a_capture_failure():
    """Un partido aún sin jugar no es un fallo de captura, y confundirlos haría creer
    que hay que arreglar el scheduler cuando solo hay que esperar."""
    mart = _mart([_mart_row(5, edge_live=0.03, valid=False)])

    ledger = bet_ledger(mart, RULE, now=COMMENCE - timedelta(hours=1))

    assert list(ledger["estado"]) == [BET_PENDING]


def test_ledger_measurable_rows_match_the_verdict():
    """Ledger y veredicto salen de la misma detección, así que no pueden discrepar."""
    mart = _mart(
        [
            _mart_row(5, edge_live=0.03, event_id="evt1", clv=0.04),
            _mart_row(10, edge_live=0.03, event_id="evt2", valid=False),
        ]
    )

    ledger = bet_ledger(mart, RULE)
    summary = run_backtest(mart, RULE)

    assert (ledger["estado"] == BET_MEASURABLE).sum() == summary["n_bets"]
    assert (ledger["estado"] != BET_MEASURABLE).sum() == summary["n_excluded"]


def test_ledger_shows_why_the_rule_fired():
    """Sin la comparación que disparó (cuota soft vs fair live) el listado no es
    auditable: no se puede comprobar a mano si la decisión era correcta."""
    ledger = bet_ledger(_mart([_mart_row(5, edge_live=0.03, clv=0.04)]), RULE)

    row = ledger.iloc[0]
    assert row["soft_odds"] == 2.10
    assert row["pinnacle_live_odds"] == 2.00
    assert row["edge_live"] == 0.03
    assert row["clv"] == 0.04
