import numpy as np
import pandas as pd
import pytest

from analysis.stats import cluster_bootstrap_ci, naive_ci, per_event_means, summarize_bets


def _bets(rows):
    """rows: lista de (event_id, clv). soft_book se rellena si no interesa."""
    return pd.DataFrame(
        [{"event_id": e, "clv": c, "soft_book": b} for e, c, *rest in rows for b in [rest[0] if rest else "williamhill"]]
    )


def _clustered_sample(n_events, per_event, spread, seed=0):
    """Apuestas muy correlacionadas dentro de cada evento: el CLV lo fija el evento y
    dentro de él las filas apenas varían. Es la forma real del dato -- snapshots del
    mismo partido, outcomes ligados, books moviéndose sobre la misma línea."""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_events):
        event_clv = rng.normal(0, spread)
        for _ in range(per_event):
            rows.append((f"evt{i}", event_clv + rng.normal(0, spread / 100)))
    return _bets(rows)


def test_per_event_means_collapses_each_event_to_one_number():
    bets = _bets([("evt1", 0.02), ("evt1", 0.04), ("evt2", 0.10)])

    means = per_event_means(bets)

    assert dict(zip(means["event_id"], means["clv"])) == {"evt1": pytest.approx(0.03), "evt2": 0.10}
    assert dict(zip(means["event_id"], means["n_bets"])) == {"evt1": 2, "evt2": 1}


def test_cluster_ci_is_wider_than_the_naive_one_on_correlated_data():
    """El N efectivo son los eventos, no las filas. Tratar 200 filas de 20 eventos como
    i.i.d. estrecha el intervalo por un factor ~sqrt(10) y produce significancia falsa."""
    bets = _clustered_sample(n_events=20, per_event=10, spread=0.05)

    naive_low, naive_high = naive_ci(bets["clv"])
    cluster_low, cluster_high = cluster_bootstrap_ci(bets)

    assert (cluster_high - cluster_low) > 2 * (naive_high - naive_low)


def test_cluster_ci_is_deterministic_for_the_same_seed():
    """Un veredicto tiene que poder re-derivarse exactamente; un CI que cambia entre
    ejecuciones no es reproducible."""
    bets = _clustered_sample(n_events=15, per_event=5, spread=0.04)

    assert cluster_bootstrap_ci(bets, seed=7) == cluster_bootstrap_ci(bets, seed=7)
    assert cluster_bootstrap_ci(bets, seed=7) != cluster_bootstrap_ci(bets, seed=8)


def test_cluster_ci_brackets_the_mean_of_event_means():
    bets = _clustered_sample(n_events=30, per_event=4, spread=0.03)

    low, high = cluster_bootstrap_ci(bets)
    point = per_event_means(bets)["clv"].mean()

    assert low <= point <= high


def test_summary_reports_rows_bets_and_events_separately():
    """Los tres números cuentan cosas distintas y confundirlos es justo el error que
    hundió el enfoque anterior."""
    bets = _bets([("evt1", 0.02), ("evt1", 0.04), ("evt2", 0.10)])

    summary = summarize_bets(bets, n_rows=500)

    assert summary["n_rows"] == 500
    assert summary["n_bets"] == 3
    assert summary["n_events"] == 2


def test_summary_of_no_bets_is_empty_not_zero():
    """Cero apuestas no es CLV cero: es ausencia de medición. Un 0.00% en el dashboard
    se leería como 'la regla empata' en vez de 'la regla no dispara'."""
    summary = summarize_bets(_bets([]).reindex(columns=["event_id", "clv", "soft_book"]), n_rows=0)

    assert summary["n_bets"] == 0
    assert summary["mean_clv"] is None
    assert summary["ci_low"] is None


def test_summary_splits_by_book_for_the_marathonbet_control():
    bets = _bets([("evt1", 0.05, "williamhill"), ("evt2", -0.01, "marathonbet")])

    by_book = {r["soft_book"]: r for r in summarize_bets(bets, n_rows=10)["by_book"]}

    assert by_book["williamhill"]["mean_clv"] == pytest.approx(0.05)
    assert by_book["marathonbet"]["mean_clv"] == pytest.approx(-0.01)


def test_cluster_ci_needs_more_than_one_event():
    """Con un solo evento no hay variación entre clusters que remuestrear: el bootstrap
    devolvería un intervalo de anchura cero, que se leería como certeza absoluta."""
    bets = _bets([("evt1", 0.02), ("evt1", 0.08)])

    assert cluster_bootstrap_ci(bets) == (None, None)
