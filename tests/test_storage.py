from datetime import datetime, timedelta

from storage.db import (
    CLV_COLUMNS_QUERY,
    CLV_SNAPSHOTS_COLUMNS,
    append_backtest_run,
    backtest_runs,
    closing_lines,
    get_connection,
    insert_snapshot_rows,
    mart_rows,
    replace_clv_snapshots,
)

COMMENCE = datetime(2026, 7, 10, 20, 0, 0)


def _row(captured_at, book, odds, outcome="Team A"):
    return {
        "captured_at": captured_at,
        "sport_key": "soccer_fifa_world_cup",
        "event_id": "evt1",
        "commence_time": COMMENCE,
        "home_team": "Team A",
        "away_team": "Team B",
        "book": book,
        "market": "h2h",
        "outcome": outcome,
        "odds": odds,
        "api_last_update": captured_at,
    }


def _row_stale(captured_at, api_last_update, book, odds, outcome="Team A"):
    row = _row(captured_at, book, odds, outcome)
    row["api_last_update"] = api_last_update
    return row


def test_schema_creation_is_idempotent(tmp_path):
    db_path = tmp_path / "odds.duckdb"
    get_connection(db_path).close()
    con = get_connection(db_path)  # segunda vez, no debe fallar
    con.close()


def test_insert_and_round_trip(tmp_path):
    con = get_connection(tmp_path / "odds.duckdb")

    inserted = insert_snapshot_rows(con, [_row(COMMENCE - timedelta(hours=1), "pinnacle", 1.90)])

    assert inserted == 1
    assert con.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1


def test_closing_lines_returns_last_pre_commence_sharp_row(tmp_path):
    con = get_connection(tmp_path / "odds.duckdb")

    rows = [
        _row(COMMENCE - timedelta(hours=6), "pinnacle", 2.00),  # sharp, más antigua
        _row(COMMENCE - timedelta(hours=1), "pinnacle", 1.85),  # sharp, cierre real
        _row(COMMENCE + timedelta(minutes=5), "pinnacle", 1.50),  # post-commence, debe excluirse
        _row(COMMENCE - timedelta(hours=2), "williamhill", 2.10),  # soft, no es el sharp_book
    ]
    insert_snapshot_rows(con, rows)

    result = closing_lines(con, "soccer_fifa_world_cup", "pinnacle")

    assert len(result) == 1
    row = result[0]
    assert row[0] == "evt1"  # event_id
    assert row[6] == 1.85  # closing_odds: la última fila sharp pre-commence


def test_closing_lines_selects_by_api_last_update_not_captured_at(tmp_path):
    con = get_connection(tmp_path / "odds.duckdb")

    rows = [
        # Sondeo temprano, pero es el precio realmente más reciente (api_last_update -6h).
        _row_stale(COMMENCE - timedelta(hours=6), COMMENCE - timedelta(hours=6), "pinnacle", 2.00),
        # Sondeo tardío (captured_at -1h) pero devuelve un precio viejo (api_last_update -8h):
        # bajo la lógica antigua (arg_max por captured_at) este ganaba por error.
        _row_stale(COMMENCE - timedelta(hours=1), COMMENCE - timedelta(hours=8), "pinnacle", 1.50),
    ]
    insert_snapshot_rows(con, rows)

    result = closing_lines(con, "soccer_fifa_world_cup", "pinnacle")

    assert len(result) == 1
    row = result[0]
    assert (
        row[6] == 2.00
    )  # closing_odds: gana el api_last_update más reciente (-6h), no el sondeo más tardío
    assert row[7] == COMMENCE - timedelta(hours=6)  # closing_last_update


def test_closing_lines_exposes_captured_at_of_winning_row(tmp_path):
    """La validez del benchmark (fuera de esta función) necesita saber CUÁNDO
    sondeamos nosotros, no solo cuándo Pinnacle actualizó su precio."""
    con = get_connection(tmp_path / "odds.duckdb")

    rows = [
        _row_stale(COMMENCE - timedelta(minutes=2), COMMENCE - timedelta(minutes=30), "pinnacle", 1.85),
    ]
    insert_snapshot_rows(con, rows)

    result = closing_lines(con, "soccer_fifa_world_cup", "pinnacle")

    assert len(result) == 1
    row = result[0]
    assert row[7] == COMMENCE - timedelta(minutes=30)  # closing_last_update (Pinnacle)
    assert row[8] == COMMENCE - timedelta(minutes=2)  # closing_captured_at (nuestro sondeo)


def _clv_row(sport_key, event_id="evt1", soft_book="williamhill", clv=0.02):
    return {
        "sport_key": sport_key,
        "event_id": event_id,
        "home_team": "Team A",
        "away_team": "Team B",
        "market": "h2h",
        "outcome": "Team A",
        "soft_book": soft_book,
        "commence_time": COMMENCE,
        "captured_at": COMMENCE - timedelta(hours=1),
        "hours_to_commence": 1.0,
        "soft_odds": 2.10,
        "pinnacle_closing_odds": 1.95,
        "pinnacle_closing_last_update": COMMENCE - timedelta(minutes=5),
        "hours_before_commence": 0.1,
        "pinnacle_fair_prob": 0.49,
        "clv": clv,
        "is_valid_closing_benchmark": True,
        "snapshot_role": "trajectory",
        "pinnacle_live_odds": 2.00,
        "pinnacle_live_fair_prob": 0.48,
        "edge_live": 0.008,
    }


def test_replace_clv_snapshots_preserves_other_sports(tmp_path):
    """--target de un deporte no debe borrar los sport_keys de otros targets."""
    con = get_connection(tmp_path / "odds.duckdb")

    replace_clv_snapshots(con, [_clv_row("soccer_usa_mls")], ["soccer_usa_mls"])
    replace_clv_snapshots(con, [_clv_row("baseball_mlb")], ["baseball_mlb"])

    counts = dict(
        con.execute("SELECT sport_key, count(*) FROM clv_snapshots GROUP BY 1").fetchall()
    )
    assert counts == {"soccer_usa_mls": 1, "baseball_mlb": 1}


def test_replace_clv_snapshots_same_sport_does_not_duplicate(tmp_path):
    con = get_connection(tmp_path / "odds.duckdb")

    replace_clv_snapshots(con, [_clv_row("soccer_usa_mls")], ["soccer_usa_mls"])
    replace_clv_snapshots(
        con, [_clv_row("soccer_usa_mls", clv=0.05)], ["soccer_usa_mls"]
    )

    rows = con.execute("SELECT clv FROM clv_snapshots").fetchall()
    assert rows == [(0.05,)]


def test_replace_clv_snapshots_deletes_sport_with_no_new_rows(tmp_path):
    """Un run que procesa un deporte sin filas nuevas limpia su parte del mart."""
    con = get_connection(tmp_path / "odds.duckdb")

    replace_clv_snapshots(con, [_clv_row("soccer_usa_mls")], ["soccer_usa_mls"])
    replace_clv_snapshots(con, [], ["soccer_usa_mls"])

    assert con.execute("SELECT count(*) FROM clv_snapshots").fetchone()[0] == 0


def test_closing_lines_uses_latest_commence_after_postponement(tmp_path):
    """Partido aplazado: la API actualiza commence_time y las capturas nuevas lo
    traen. El cierre debe evaluarse contra el ÚLTIMO kickoff conocido, no contra
    el que traía cada fila vieja."""
    con = get_connection(tmp_path / "odds.duckdb")
    new_commence = COMMENCE + timedelta(minutes=16)

    rows = [
        # ráfaga de cierre programada para el kickoff original
        _row(COMMENCE - timedelta(minutes=2), "pinnacle", 1.85),
        # captura posterior (cualquier book) ya con el kickoff aplazado
        {**_row(COMMENCE + timedelta(minutes=5), "williamhill", 1.90), "commence_time": new_commence},
    ]
    insert_snapshot_rows(con, rows)

    result = closing_lines(con, "soccer_fifa_world_cup", "pinnacle")

    assert len(result) == 1
    row = result[0]
    assert row[5] == new_commence  # commence canónico, no el de la fila del cierre
    assert row[8] == COMMENCE - timedelta(minutes=2)  # closing_captured_at intacto
    # la validez (en analysis/report.py) saldrá de new_commence - closing_captured_at
    # = 18 min > 15 min => benchmark inválido, como debe ser


def test_soft_snapshots_include_rows_between_old_and_new_commence(tmp_path):
    """Con el kickoff aplazado, una captura soft posterior al kickoff viejo pero
    anterior al nuevo sigue siendo pre-partido y debe contar."""
    from storage.db import soft_snapshots

    con = get_connection(tmp_path / "odds.duckdb")
    new_commence = COMMENCE + timedelta(hours=1)

    rows = [
        {**_row(COMMENCE + timedelta(minutes=10), "williamhill", 2.0), "commence_time": new_commence},
    ]
    insert_snapshot_rows(con, rows)

    result = soft_snapshots(con, "soccer_fifa_world_cup", ["williamhill"])
    assert len(result) == 1
    assert result[0][5] == new_commence


def test_clv_columns_constant_matches_the_real_table(tmp_path):
    """CLV_SNAPSHOTS_COLUMNS gobierna el INSERT y la detección de esquema antiguo, pero el
    DDL se escribe aparte: si divergen, el mart se recrearía en bucle en cada ETL."""
    con = get_connection(tmp_path / "odds.duckdb")
    replace_clv_snapshots(con, [], [])

    columns = [r[0] for r in con.execute(CLV_COLUMNS_QUERY).fetchall()]

    assert columns == CLV_SNAPSHOTS_COLUMNS


def test_clv_snapshots_recreated_when_schema_is_outdated(tmp_path):
    """CREATE TABLE IF NOT EXISTS no añade columnas nuevas a una DB ya existente: sin
    recrear, el ETL fallaría contra cualquier mart materializado antes del carril live."""
    con = get_connection(tmp_path / "odds.duckdb")
    con.execute("CREATE TABLE clv_snapshots (sport_key VARCHAR, clv DOUBLE)")

    replace_clv_snapshots(con, [_clv_row("soccer_usa_mls")], ["soccer_usa_mls"])

    columns = [r[0] for r in con.execute(CLV_COLUMNS_QUERY).fetchall()]
    assert columns == CLV_SNAPSHOTS_COLUMNS
    assert con.execute("SELECT count(*) FROM clv_snapshots").fetchone()[0] == 1


def test_clv_snapshots_not_recreated_when_schema_is_current(tmp_path):
    """El guard solo debe disparar ante un esquema distinto: si recreara siempre, cada run
    con --target borraría los demás deportes del mart."""
    con = get_connection(tmp_path / "odds.duckdb")
    replace_clv_snapshots(con, [_clv_row("soccer_usa_mls")], ["soccer_usa_mls"])

    replace_clv_snapshots(con, [_clv_row("baseball_mlb")], ["baseball_mlb"])

    sports = {r[0] for r in con.execute("SELECT DISTINCT sport_key FROM clv_snapshots").fetchall()}
    assert sports == {"soccer_usa_mls", "baseball_mlb"}


def _backtest_run(run_at, mean_clv=0.012, is_primary=True):
    return {
        "run_at": run_at,
        "git_commit": "abc1234",
        "rule_version": "edge-a-v1",
        "rule_params": '{"threshold": 0.02}',
        "is_primary_rule": is_primary,
        "n_rows": 1000,
        "n_bets": 23,
        "n_events": 20,
        "n_excluded": 2,
        "mean_clv": mean_clv,
        "ci_low": -0.01,
        "ci_high": 0.03,
        "naive_ci_low": 0.005,
        "naive_ci_high": 0.019,
        "hit_rate": 0.52,
        "by_book": '[{"soft_book": "marathonbet"}]',
    }


def test_backtest_runs_round_trip(tmp_path):
    con = get_connection(tmp_path / "t.duckdb")
    append_backtest_run(con, _backtest_run(datetime(2026, 8, 10, 12, 0, 0)))

    stored = backtest_runs(con)

    assert len(stored) == 1
    assert stored.iloc[0]["rule_version"] == "edge-a-v1"
    assert stored.iloc[0]["n_events"] == 20
    assert stored.iloc[0]["rule_params"] == '{"threshold": 0.02}'


def test_backtest_runs_is_append_only_and_newest_first(tmp_path):
    """El historial de veredictos no se sobrescribe: un run viejo sigue siendo evidencia."""
    con = get_connection(tmp_path / "t.duckdb")
    append_backtest_run(con, _backtest_run(datetime(2026, 8, 10, 12, 0, 0), mean_clv=0.01))
    append_backtest_run(con, _backtest_run(datetime(2026, 8, 11, 12, 0, 0), mean_clv=0.02))

    stored = backtest_runs(con)

    assert len(stored) == 2
    assert stored.iloc[0]["mean_clv"] == 0.02


def test_backtest_runs_is_empty_before_any_run(tmp_path):
    con = get_connection(tmp_path / "t.duckdb")

    assert backtest_runs(con).empty


def test_mart_rows_returns_both_lanes(tmp_path):
    con = get_connection(tmp_path / "t.duckdb")
    replace_clv_snapshots(con, [_clv_row("soccer_usa_mls")], ["soccer_usa_mls"])

    mart = mart_rows(con)

    assert len(mart) == 1
    for column in ("clv", "edge_live", "pinnacle_live_fair_prob"):
        assert column in mart.columns
