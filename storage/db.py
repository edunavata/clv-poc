"""Persistencia point-in-time de cuotas: la tabla snapshots nunca sobrescribe, solo inserta.

Ver Tarea 3 (esquema) y Tarea 7 (lógica de línea de cierre) del roadmap de Edu.
"""

import logging
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    captured_at     TIMESTAMP NOT NULL,
    sport_key       VARCHAR NOT NULL,
    event_id        VARCHAR NOT NULL,
    commence_time   TIMESTAMP NOT NULL,
    home_team       VARCHAR NOT NULL,
    away_team       VARCHAR NOT NULL,
    book            VARCHAR NOT NULL,
    market          VARCHAR NOT NULL,
    outcome         VARCHAR NOT NULL,
    odds            DOUBLE NOT NULL,
    api_last_update TIMESTAMP NOT NULL
)
"""

# Los partidos se aplazan: la API actualiza commence_time y cada snapshot guarda el
# valor vigente en su captura. El commence canónico de un evento es el de su captura
# más reciente (cualquier book) -- usar el de cada fila mezclaría kickoffs viejos y
# haría pasar por válido un "cierre" sondeado mucho antes del kickoff real.
LATEST_COMMENCE_CTE = """
WITH latest_commence AS (
    SELECT event_id, arg_max(commence_time, captured_at) AS commence_time
    FROM snapshots
    WHERE sport_key = ?
    GROUP BY event_id
)
"""

CLOSING_LINES_QUERY = (
    LATEST_COMMENCE_CTE
    + """
SELECT s.event_id, s.market, s.outcome, s.home_team, s.away_team, l.commence_time,
       arg_max(s.odds, s.api_last_update)        AS closing_odds,
       max(s.api_last_update)                    AS closing_last_update,
       arg_max(s.captured_at, s.api_last_update) AS closing_captured_at
FROM snapshots s JOIN latest_commence l USING (event_id)
WHERE s.sport_key = ? AND s.book = ? AND s.api_last_update < l.commence_time
GROUP BY s.event_id, s.market, s.outcome, s.home_team, s.away_team, l.commence_time
"""
)

INSERT_QUERY = """
INSERT INTO snapshots
    (captured_at, sport_key, event_id, commence_time, home_team, away_team,
     book, market, outcome, odds, api_last_update)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# Todos los snapshots pre-commence de las soft books de un target. A diferencia de
# closing_lines NO colapsa a la última fila: devuelve cada snapshot, porque el análisis
# de CLV es por-snapshot (queremos ver la trayectoria según se acerca el cierre).
# El placeholder de books se expande en Python según cuántas soft books haya.
# Mismo commence canónico que closing_lines (ver LATEST_COMMENCE_CTE).
SOFT_SNAPSHOTS_QUERY = (
    LATEST_COMMENCE_CTE
    + """
SELECT s.event_id, s.market, s.outcome, s.home_team, s.away_team, l.commence_time,
       s.book, s.captured_at, s.odds
FROM snapshots s JOIN latest_commence l USING (event_id)
WHERE s.sport_key = ? AND s.captured_at < l.commence_time AND s.book IN ({books})
"""
)

# Pinnacle instante a instante, para la REGLA DE DETECCIÓN (no para el cierre): en cada
# captured_at, el precio sharp que se veía en ese momento. Cada poll pide sharp y soft en
# la misma llamada, así que el emparejamiento es por igualdad exacta de captured_at --
# nunca por vecino más cercano, que colaría información de otro instante.
#
# Solo devuelve instantes con el mercado COMPLETO: devig normaliza sobre los outcomes
# presentes, y si falta uno (p. ej. el empate) el overround sale mal y el fair queda
# inflado. "Completo" se deduce del dato -- el mayor nº de outcomes observado para ese
# (event, market) entre todos los books e instantes -- en vez de hardcodear 2-way vs
# 3-way. Se usa max y no la moda por dos razones: la moda empata cuando hay tantos
# instantes completos como incompletos (y desempata de forma no determinista), y ante la
# duda conviene equivocarse marcando un instante como incompleto (NULL honesto) antes que
# darlo por bueno y devig-ar sobre un mercado al que le falta un outcome.
PINNACLE_LIVE_QUERY = (
    LATEST_COMMENCE_CTE
    + """
, expected_outcomes AS (
    SELECT event_id, market, max(n_outcomes) AS n_expected
    FROM (
        SELECT event_id, market, book, captured_at, count(*) AS n_outcomes
        FROM snapshots
        WHERE sport_key = ?
        GROUP BY 1, 2, 3, 4
    )
    GROUP BY 1, 2
),
sharp_instant AS (
    SELECT event_id, market, captured_at, count(*) AS n_outcomes
    FROM snapshots
    WHERE sport_key = ? AND book = ?
    GROUP BY 1, 2, 3
)
SELECT s.event_id, s.market, s.outcome, s.captured_at, s.odds
FROM snapshots s
JOIN latest_commence l USING (event_id)
JOIN sharp_instant i USING (event_id, market, captured_at)
JOIN expected_outcomes e USING (event_id, market)
WHERE s.sport_key = ? AND s.book = ? AND s.captured_at < l.commence_time
  AND i.n_outcomes = e.n_expected
"""
)

# Mart derivado: cada run regenera los sport_keys que procesa (delete + insert por
# deporte). No es append-only como snapshots -- es una vista materializada del cálculo
# de CLV, siempre regenerable.
CLV_SNAPSHOTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS clv_snapshots (
    sport_key                    VARCHAR NOT NULL,
    event_id                     VARCHAR NOT NULL,
    home_team                    VARCHAR NOT NULL,
    away_team                    VARCHAR NOT NULL,
    market                       VARCHAR NOT NULL,
    outcome                      VARCHAR NOT NULL,
    soft_book                    VARCHAR NOT NULL,
    commence_time                TIMESTAMP NOT NULL,
    captured_at                  TIMESTAMP NOT NULL,
    hours_to_commence            DOUBLE NOT NULL,
    soft_odds                    DOUBLE NOT NULL,
    pinnacle_closing_odds        DOUBLE NOT NULL,
    pinnacle_closing_last_update TIMESTAMP NOT NULL,
    hours_before_commence        DOUBLE NOT NULL,
    pinnacle_fair_prob           DOUBLE NOT NULL,
    clv                          DOUBLE,
    is_valid_closing_benchmark   BOOLEAN NOT NULL,
    snapshot_role                VARCHAR NOT NULL,
    pinnacle_live_odds           DOUBLE,
    pinnacle_live_fair_prob      DOUBLE,
    edge_live                    DOUBLE
)
"""

# Dos carriles por fila, y la diferencia es el eje del proyecto:
#   - cierre (pinnacle_closing_*, pinnacle_fair_prob, clv): información POSTERIOR al
#     instante. Solo vale para VALIDAR una apuesta ya decidida.
#   - live (pinnacle_live_*, edge_live): información del PROPIO instante. Es lo único
#     que la regla de detección puede mirar. NULL cuando no hay Pinnacle completo ahí.
CLV_SNAPSHOTS_COLUMNS = [
    "sport_key",
    "event_id",
    "home_team",
    "away_team",
    "market",
    "outcome",
    "soft_book",
    "commence_time",
    "captured_at",
    "hours_to_commence",
    "soft_odds",
    "pinnacle_closing_odds",
    "pinnacle_closing_last_update",
    "hours_before_commence",
    "pinnacle_fair_prob",
    "clv",
    "is_valid_closing_benchmark",
    "snapshot_role",
    "pinnacle_live_odds",
    "pinnacle_live_fair_prob",
    "edge_live",
]

INSERT_CLV_QUERY = f"""
INSERT INTO clv_snapshots ({", ".join(CLV_SNAPSHOTS_COLUMNS)})
VALUES ({", ".join("?" for _ in CLV_SNAPSHOTS_COLUMNS)})
"""

CLV_COLUMNS_QUERY = """
SELECT column_name FROM information_schema.columns
WHERE table_name = 'clv_snapshots' ORDER BY ordinal_position
"""


def get_connection(db_path: str | Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Abre (o crea) la base DuckDB en db_path y aplica el esquema (idempotente).

    read_only=True abre sin aplicar SCHEMA (requiere escritura) y permite lectura
    concurrente con el daemon, que abre/cierra su conexión por cada poll en vez de
    mantenerla abierta.
    """
    db_path = Path(db_path)
    if read_only:
        return duckdb.connect(str(db_path), read_only=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(SCHEMA)
    return con


def insert_snapshot_rows(con: duckdb.DuckDBPyConnection, rows: list[dict]) -> int:
    """INSERT-only: nunca actualiza filas existentes, cada llamada solo añade."""
    for row in rows:
        con.execute(
            INSERT_QUERY,
            [
                row["captured_at"],
                row["sport_key"],
                row["event_id"],
                row["commence_time"],
                row["home_team"],
                row["away_team"],
                row["book"],
                row["market"],
                row["outcome"],
                row["odds"],
                row["api_last_update"],
            ],
        )
    return len(rows)


def closing_lines(con: duckdb.DuckDBPyConnection, sport_key: str, sharp_book: str) -> list[tuple]:
    """Última fila de sharp_book por api_last_update < commence_time (timestamp de validez
    del propio precio, no el instante de nuestro sondeo), por evento+outcome."""
    return con.execute(CLOSING_LINES_QUERY, [sport_key, sport_key, sharp_book]).fetchall()


def soft_snapshots(
    con: duckdb.DuckDBPyConnection, sport_key: str, soft_books: list[str]
) -> list[tuple]:
    """Todos los snapshots pre-commence de las soft books dadas (sin colapsar). Vacío si no hay books."""
    if not soft_books:
        return []
    placeholders = ", ".join("?" for _ in soft_books)
    query = SOFT_SNAPSHOTS_QUERY.format(books=placeholders)
    return con.execute(query, [sport_key, sport_key, *soft_books]).fetchall()


def pinnacle_live_snapshots(
    con: duckdb.DuckDBPyConnection, sport_key: str, sharp_book: str
) -> list[tuple]:
    """Precios sharp instante a instante, solo de instantes con el mercado completo.

    Alimenta la DETECCIÓN. A diferencia de closing_lines(), no colapsa a una fila por
    outcome: devuelve el mercado tal como se veía en cada captured_at.
    """
    return con.execute(
        PINNACLE_LIVE_QUERY,
        [sport_key, sport_key, sport_key, sharp_book, sport_key, sharp_book],
    ).fetchall()


def _ensure_clv_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Crea clv_snapshots, recreándola si sus columnas no son las esperadas.

    CREATE TABLE IF NOT EXISTS es un no-op silencioso cuando el esquema cambia: sin esta
    comprobación, una DB antigua seguiría viva sin las columnas nuevas y el INSERT
    fallaría con un error que no dice nada del motivo real. El mart es 100% regenerable
    desde snapshots, así que recrearlo es seguro -- pero deja los otros sport_keys sin
    materializar hasta que se relance el ETL sin --target, y por eso se avisa.
    """
    existing = [r[0] for r in con.execute(CLV_COLUMNS_QUERY).fetchall()]
    if existing and existing != CLV_SNAPSHOTS_COLUMNS:
        logger.warning(
            "clv_snapshots tiene un esquema antiguo (%d columnas vs %d esperadas): se "
            "recrea. Relanza el ETL sin --target para rematerializar todos los deportes.",
            len(existing),
            len(CLV_SNAPSHOTS_COLUMNS),
        )
        con.execute("DROP TABLE clv_snapshots")
    con.execute(CLV_SNAPSHOTS_SCHEMA)


def replace_clv_snapshots(
    con: duckdb.DuckDBPyConnection, rows: list[dict], sport_keys: list[str]
) -> int:
    """Regenera clv_snapshots solo para sport_keys (delete + insert) e inserta rows.

    Idempotente por deporte: un run con --target no borra los sport_keys de otros
    targets ya materializados.
    """
    _ensure_clv_schema(con)
    if sport_keys:
        placeholders = ", ".join("?" for _ in sport_keys)
        con.execute(f"DELETE FROM clv_snapshots WHERE sport_key IN ({placeholders})", sport_keys)
    for row in rows:
        con.execute(INSERT_CLV_QUERY, [row[col] for col in CLV_SNAPSHOTS_COLUMNS])
    return len(rows)
