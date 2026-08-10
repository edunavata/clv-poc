from datetime import UTC, datetime

import pytest

from client.odds_api import OddsApiClient, OddsApiError
from config import Target
from scheduler.capture import capture_target, parse_bookmaker_rows
from storage.db import get_connection

EVENT_FIXTURE = {
    "id": "event_id_123",
    "sport_key": "soccer_fifa_world_cup",
    "commence_time": "2026-07-10T20:00:00Z",
    "home_team": "Portugal",
    "away_team": "Spain",
    "bookmakers": [
        {
            "key": "pinnacle",
            "title": "Pinnacle",
            "last_update": "2026-07-06T10:00:00Z",  # nivel bookmaker, NO debe usarse
            "markets": [
                {
                    "key": "h2h",
                    "last_update": "2026-07-06T10:46:09Z",  # nivel mercado, SÍ debe usarse
                    "outcomes": [
                        {"name": "Portugal", "price": 2.50},
                        {"name": "Spain", "price": 1.52},
                    ],
                }
            ],
        }
    ],
}


def test_parse_bookmaker_rows_uses_market_level_last_update():
    captured_at = datetime(2026, 7, 6, 12, 0, 0)

    rows = parse_bookmaker_rows(EVENT_FIXTURE, "soccer_fifa_world_cup", captured_at)

    assert len(rows) == 2
    row = rows[0]
    assert row["event_id"] == "event_id_123"
    assert row["book"] == "pinnacle"
    assert row["market"] == "h2h"
    assert row["outcome"] == "Portugal"
    assert row["odds"] == 2.50
    assert row["api_last_update"] == datetime(2026, 7, 6, 10, 46, 9, tzinfo=UTC)


@pytest.fixture
def target():
    return Target(
        name="world_cup_2026",
        active=True,
        sport_key="soccer_fifa_world_cup",
        markets=["h2h"],
        sharp_book="pinnacle",
        soft_books=["williamhill"],
        poll_interval_hours=3,
    )


def test_capture_target_aborts_when_quota_margin_not_respected(target, tmp_path, monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "test-key")
    client = OddsApiClient()
    monkeypatch.setattr(
        client, "get_usage", lambda: {"remaining": "10", "used": "490", "last": "0"}
    )
    con = get_connection(tmp_path / "odds.duckdb")

    result = capture_target(
        client, con, target, min_remaining_credits=20, captured_at=datetime.now(UTC)
    )

    assert result.ok is False
    assert "cuota insuficiente" in result.reason


def _stub_odds(monkeypatch, client, remaining_after="9"):
    def fake_get_odds(*args, **kwargs):
        if kwargs.get("dry_run") is False:
            return {"data": [], "estimated_cost": 1, "requests_remaining": remaining_after}
        return {"dry_run": True, "estimated_cost": 1, "url": "", "params": {}}

    monkeypatch.setattr(client, "get_odds", fake_get_odds)


def test_capture_target_spends_the_reserve_for_closing(target, tmp_path, monkeypatch):
    """El suelo de créditos protege trayectoria, nunca cierre: un evento entra en el
    veredicto solo si tiene AMBAS patas (apuesta de trayectoria + benchmark de cierre),
    así que con la cuota justa lo racional es completar los pares ya pagados y dejar de
    detectar apuestas nuevas que no se van a poder validar."""
    monkeypatch.setenv("ODDS_API_KEY", "test-key")
    client = OddsApiClient()
    monkeypatch.setattr(
        client, "get_usage", lambda: {"remaining": "10", "used": "490", "last": "0"}
    )
    _stub_odds(monkeypatch, client)
    con = get_connection(tmp_path / "odds.duckdb")

    result = capture_target(
        client,
        con,
        target,
        min_remaining_credits=20,
        captured_at=datetime.now(UTC),
        is_closing=True,
    )

    assert result.ok is True


def test_capture_target_aborts_closing_when_credits_below_cost(target, tmp_path, monkeypatch):
    """El cierre puede gastarse la reserva, pero no puede gastar crédito que no existe:
    por debajo del coste de la llamada aborta limpio en vez de lanzar una petición que
    la API rechazaría."""
    monkeypatch.setenv("ODDS_API_KEY", "test-key")
    client = OddsApiClient()
    monkeypatch.setattr(client, "get_usage", lambda: {"remaining": "0", "used": "500", "last": "1"})

    def explode(*args, **kwargs):
        if kwargs.get("dry_run") is False:
            raise AssertionError("no debe llamarse a /odds sin crédito")
        return {"dry_run": True, "estimated_cost": 1, "url": "", "params": {}}

    monkeypatch.setattr(client, "get_odds", explode)
    con = get_connection(tmp_path / "odds.duckdb")

    result = capture_target(
        client,
        con,
        target,
        min_remaining_credits=20,
        captured_at=datetime.now(UTC),
        is_closing=True,
    )

    assert result.ok is False
    assert "cuota agotada" in result.reason


def test_capture_target_closing_proceeds_with_exactly_enough_credits(target, tmp_path, monkeypatch):
    """Frontera: remaining == coste sigue siendo suficiente."""
    monkeypatch.setenv("ODDS_API_KEY", "test-key")
    client = OddsApiClient()
    monkeypatch.setattr(client, "get_usage", lambda: {"remaining": "1", "used": "499", "last": "1"})
    _stub_odds(monkeypatch, client, remaining_after="0")
    con = get_connection(tmp_path / "odds.duckdb")

    result = capture_target(
        client,
        con,
        target,
        min_remaining_credits=20,
        captured_at=datetime.now(UTC),
        is_closing=True,
    )

    assert result.ok is True


def test_capture_target_isolates_api_failure(target, tmp_path, monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "test-key")
    client = OddsApiClient()
    monkeypatch.setattr(client, "get_usage", lambda: {"remaining": "498", "used": "2", "last": "0"})

    def raise_error(*args, **kwargs):
        if kwargs.get("dry_run") is False:
            raise OddsApiError("simulated network failure")
        return {"dry_run": True, "estimated_cost": 1, "url": "", "params": {}}

    monkeypatch.setattr(client, "get_odds", raise_error)
    con = get_connection(tmp_path / "odds.duckdb")

    result = capture_target(
        client, con, target, min_remaining_credits=20, captured_at=datetime.now(UTC)
    )

    assert result.ok is False
    assert "simulated network failure" in result.reason
