"""M0 -- Verificación de viabilidad de la detección por instante (solo lectura, 0 créditos).

Antes de tocar el esquema hay que confirmar tres cosas sobre los datos ya capturados:

1. ¿En cuántos snapshots soft está el mercado COMPLETO de Pinnacle en el MISMO
   captured_at? La detección compara la cuota soft contra el precio justo de-vig de
   Pinnacle en vivo, y el de-vig necesita todos los outcomes del mercado. Sin mercado
   completo no hay detección posible en ese instante (NULL honesto, sin backfill).
2. ¿Qué pinta tiene la distribución de edge_live y cuántas apuestas dispararía cada
   umbral candidato? Esto calibra el N esperado ANTES de diseñar la estadística.
3. ¿Qué fracción de los disparos cae dentro de la ráfaga de cierre (T-6/T-2 min)?
   Esas apuestas tienen CLV ~0 por construcción y sesgan el resultado a la baja.

"Mercado completo" se define por dato, no por conocimiento del deporte: el número de
outcomes esperado de un (event_id, market) es el recuento modal observado a lo largo
de su vida entre todos los books. Así funciona igual con mercados 2-way y 3-way.

Uso:
    uv run python scripts/check_pinnacle_live_coverage.py
    uv run python scripts/check_pinnacle_live_coverage.py --db data/odds.duckdb
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from config import load_config  # noqa: E402
from storage.db import get_connection  # noqa: E402

SHARP_BOOK = "pinnacle"
THRESHOLDS = [0.0, 0.01, 0.02, 0.03, 0.05]

# CTEs compartidos: kickoff canónico, mercado completo y precio justo en vivo de Pinnacle.
# Definidos una vez y reutilizados por todas las consultas del script.
BASE_CTES = f"""
WITH canon AS (
    SELECT event_id, arg_max(commence_time, captured_at) AS commence_time
    FROM snapshots
    GROUP BY event_id
),
outcomes_per_instant AS (
    SELECT event_id, market, book, captured_at, count(*) AS n_outcomes
    FROM snapshots
    GROUP BY 1, 2, 3, 4
),
expected_outcomes AS (
    SELECT event_id, market, mode(n_outcomes) AS n_expected
    FROM outcomes_per_instant
    GROUP BY 1, 2
),
pinnacle_market AS (
    SELECT event_id, market, captured_at,
           count(*)        AS n_outcomes,
           sum(1.0 / odds) AS overround
    FROM snapshots
    WHERE book = '{SHARP_BOOK}'
    GROUP BY 1, 2, 3
),
pinnacle_live AS (
    SELECT p.event_id, p.market, p.captured_at, p.outcome,
           p.odds                          AS pinnacle_live_odds,
           (1.0 / p.odds) / m.overround    AS live_fair_prob
    FROM snapshots p
    JOIN pinnacle_market m USING (event_id, market, captured_at)
    JOIN expected_outcomes e USING (event_id, market)
    WHERE p.book = '{SHARP_BOOK}' AND m.n_outcomes = e.n_expected
),
soft AS (
    SELECT s.sport_key, s.event_id, s.market, s.outcome, s.book, s.captured_at, s.odds,
           (epoch(c.commence_time) - epoch(s.captured_at)) / 3600.0 AS hours_to_commence
    FROM snapshots s
    JOIN canon c USING (event_id)
    WHERE s.book <> '{SHARP_BOOK}' AND s.captured_at < c.commence_time
),
joined AS (
    SELECT soft.*,
           pl.pinnacle_live_odds,
           pl.live_fair_prob,
           soft.odds * pl.live_fair_prob - 1 AS edge_live
    FROM soft
    LEFT JOIN pinnacle_live pl USING (event_id, market, outcome, captured_at)
)
"""

COVERAGE_BY_SPORT = (
    BASE_CTES
    + """
SELECT sport_key,
       count(*)                                  AS soft_rows,
       count(live_fair_prob)                     AS with_live_pinnacle,
       count(live_fair_prob) * 1.0 / count(*)    AS coverage,
       count(DISTINCT event_id)                  AS events
FROM joined
GROUP BY 1
ORDER BY soft_rows DESC
"""
)

COVERAGE_BY_HORIZON = (
    BASE_CTES
    + """
SELECT CASE
           WHEN hours_to_commence <= 0.25 THEN 'a) <=15min'
           WHEN hours_to_commence <= 1    THEN 'b) 15min-1h'
           WHEN hours_to_commence <= 3    THEN 'c) 1-3h'
           WHEN hours_to_commence <= 6    THEN 'd) 3-6h'
           WHEN hours_to_commence <= 12   THEN 'e) 6-12h'
           WHEN hours_to_commence <= 24   THEN 'f) 12-24h'
           ELSE                                'g) >24h'
       END                                       AS horizonte,
       count(*)                                  AS soft_rows,
       count(live_fair_prob)                     AS with_live_pinnacle,
       count(live_fair_prob) * 1.0 / count(*)    AS coverage
FROM joined
GROUP BY 1
ORDER BY 1
"""
)

EDGE_DISTRIBUTION = (
    BASE_CTES
    + """
SELECT count(*)                        AS n,
       min(edge_live)                  AS p_min,
       quantile_cont(edge_live, 0.05)  AS p05,
       quantile_cont(edge_live, 0.25)  AS p25,
       median(edge_live)               AS p50,
       quantile_cont(edge_live, 0.75)  AS p75,
       quantile_cont(edge_live, 0.95)  AS p95,
       quantile_cont(edge_live, 0.99)  AS p99,
       max(edge_live)                  AS p_max,
       avg(edge_live)                  AS mean
FROM joined
WHERE edge_live IS NOT NULL
"""
)

# n_bets aquí = primer disparo por (event, market, outcome, book), la política de dedup
# primaria acordada. n_rows es el recuento sin deduplicar, para ver el factor de inflación.
TRIGGERS_BY_THRESHOLD = (
    BASE_CTES
    + """
SELECT count(*)                                          AS n_rows,
       count(DISTINCT (event_id, market, outcome, book)) AS n_bets,
       count(DISTINCT event_id)                          AS n_events,
       count(DISTINCT book)                              AS n_books,
       avg(edge_live)                                    AS avg_edge
FROM joined
WHERE edge_live > ?
"""
)

TRIGGERS_BY_BOOK = (
    BASE_CTES
    + """
SELECT book,
       count(*)                                          AS n_rows,
       count(DISTINCT (event_id, market, outcome, book)) AS n_bets,
       count(DISTINCT event_id)                          AS n_events,
       avg(edge_live)                                    AS avg_edge
FROM joined
WHERE edge_live > ?
GROUP BY 1
ORDER BY n_bets DESC
"""
)

CLOSING_BURST_SHARE = (
    BASE_CTES
    + """
SELECT count(*)                                                       AS n_rows,
       sum((hours_to_commence <= 0.25)::INT)                          AS in_burst,
       sum((hours_to_commence <= 0.25)::INT) * 1.0 / count(*)         AS burst_share,
       sum((hours_to_commence <= 0.5)::INT) * 1.0 / count(*)          AS share_30min,
       sum((hours_to_commence <= 1)::INT) * 1.0 / count(*)            AS share_1h
FROM joined
WHERE edge_live > ?
"""
)


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2%}"


def _table(rows: list[tuple], headers: list[str], formats: list[str]) -> None:
    widths = [len(h) for h in headers]
    cells = []
    for row in rows:
        formatted = [format(v, f) if v is not None and f else str(v) for v, f in zip(row, formats)]
        cells.append(formatted)
        widths = [max(w, len(c)) for w, c in zip(widths, formatted)]
    print("  " + "  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for formatted in cells:
        print("  " + "  ".join(c.ljust(w) for c, w in zip(formatted, widths)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", help="Ruta a la DuckDB (por defecto, la de config.yaml).")
    args = parser.parse_args(argv)

    db_path = args.db or load_config().db_path
    print(f"DB: {db_path}  (solo lectura, 0 créditos de API)\n")

    con = get_connection(db_path, read_only=True)
    try:
        total = con.execute(
            "SELECT count(*), count(DISTINCT event_id), count(DISTINCT captured_at),"
            " min(captured_at), max(captured_at) FROM snapshots"
        ).fetchone()
        print(
            f"snapshots: {total[0]:,} filas | {total[1]} eventos | {total[2]} instantes"
            f" | {total[3]:%Y-%m-%d} -> {total[4]:%Y-%m-%d}\n"
        )

        print("== 1a. Cobertura de Pinnacle en vivo (mismo captured_at, mercado completo) por deporte")
        _table(
            con.execute(COVERAGE_BY_SPORT).fetchall(),
            ["sport_key", "filas_soft", "con_pinn_live", "cobertura", "eventos"],
            ["", ",", ",", ".1%", ","],
        )

        print("\n== 1b. Cobertura por horizonte hasta el kickoff")
        _table(
            con.execute(COVERAGE_BY_HORIZON).fetchall(),
            ["horizonte", "filas_soft", "con_pinn_live", "cobertura"],
            ["", ",", ",", ".1%"],
        )

        print("\n== 2a. Distribución de edge_live (soft_odds * fair_prob_live - 1)")
        d = con.execute(EDGE_DISTRIBUTION).fetchone()
        if d[0] == 0:
            print("  (sin filas con Pinnacle en vivo -- detección por instante NO viable)")
        else:
            print(f"  n={d[0]:,}  media={_pct(d[9])}")
            labels = ["min", "p05", "p25", "p50", "p75", "p95", "p99", "max"]
            print("  " + "  ".join(f"{lab}={_pct(v)}" for lab, v in zip(labels, d[1:9])))

        print("\n== 2b. Apuestas disparadas por umbral (dedup: 1ª vez por evento/mercado/outcome/book)")
        rows = []
        for th in THRESHOLDS:
            r = con.execute(TRIGGERS_BY_THRESHOLD, [th]).fetchone()
            rows.append((f"{th:.0%}", r[0], r[1], r[2], r[3], r[4]))
        _table(
            rows,
            ["umbral", "n_rows", "n_bets", "n_events", "n_books", "edge_medio"],
            ["", ",", ",", ",", ",", "+.2%"],
        )

        print("\n== 2c. Split por book (umbral 2%) -- marathonbet es el control casi-sharp")
        by_book = con.execute(TRIGGERS_BY_BOOK, [0.02]).fetchall()
        if by_book:
            _table(
                by_book,
                ["book", "n_rows", "n_bets", "n_events", "edge_medio"],
                ["", ",", ",", ",", "+.2%"],
            )
        else:
            print("  (ningún disparo al 2%)")

        print("\n== 3. Cuota de disparos dentro de la ráfaga de cierre (umbral 2%)")
        b = con.execute(CLOSING_BURST_SHARE, [0.02]).fetchone()
        if b[0]:
            print(
                f"  n_rows={b[0]:,} | <=15min: {b[1]:,} ({b[2]:.1%})"
                f" | <=30min: {b[3]:.1%} | <=1h: {b[4]:.1%}"
            )
        else:
            print("  (ningún disparo al 2%)")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
