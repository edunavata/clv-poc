"""Regla de detección: convierte snapshots (observaciones) en apuestas (decisiones).

Un snapshot no es una apuesta. Promediar el CLV de todos los snapshots equivale a apostar
a todos los lados de todos los mercados, y a eso siempre se le come el margen: por eso la
media global sale en torno al -7% y no dice nada sobre si hay señal. El edge, si existe,
es una propiedad de una REGLA: el CLV medio del subconjunto de apuestas que dispara.

De ahí la separación en dos fases, que este módulo hace estructural y no de palabra:

    detect()   -- mira SOLO información del instante (cuota soft vs fair de-vig de
                  Pinnacle en ese mismo captured_at). No puede ver el cierre porque el
                  cierre todavía no existe cuando se decide apostar.
    validate() -- junta el cierre DESPUÉS, ya con las apuestas fijadas, y mide su CLV.

Si la selección pudiera mirar el CLV, elegiría a posteriori las que ya sabe que ganaron:
con suficientes snapshots siempre hay algún CLV positivo por ruido. Eso no es un edge, es
seleccionar sobre el resultado. detect() rechaza cualquier frame que traiga columnas de
cierre para que ese error no pueda cometerse por descuido.

El backtest es offline sobre lo ya capturado: no gasta un solo crédito de API.
"""

import argparse
import json
import logging
import subprocess
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime

import pandas as pd

from analysis.stats import summarize_bets
from config import DetectionRule, load_config, load_dotenv
from storage.db import append_backtest_run, get_connection, mart_rows

logger = logging.getLogger(__name__)

# Lo único que se veía en el instante de decidir. Todo lo demás -- clv,
# pinnacle_closing_*, pinnacle_fair_prob, is_valid_closing_benchmark -- es información
# del futuro respecto a esa decisión.
DETECTION_COLUMNS = [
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
    "pinnacle_live_odds",
    "pinnacle_live_fair_prob",
    "edge_live",
]

# Identifica una selección apostable: el mismo outcome en el mismo book del mismo
# mercado. Dos books sobre el mismo outcome son dos apuestas distintas.
SELECTION_KEY = ["sport_key", "event_id", "market", "outcome", "soft_book"]

# Identifica una fila del mart: una selección en un instante concreto.
SNAPSHOT_KEY = SELECTION_KEY + ["captured_at"]

DEDUP_POLICIES = ("first_per_selection", "per_episode", "all_rows")


def detection_frame(mart: pd.DataFrame) -> pd.DataFrame:
    """Proyecta el mart a lo que la detección tiene permitido mirar."""
    return mart[DETECTION_COLUMNS].copy()


def _assert_blind_to_the_close(frame: pd.DataFrame) -> None:
    leaked = [c for c in frame.columns if c not in DETECTION_COLUMNS]
    if leaked:
        raise ValueError(
            "La detección no puede ver información posterior al instante de decidir. "
            f"Columnas prohibidas en el frame: {sorted(leaked)}. "
            "Pásalo por detection_frame() antes de llamar a detect()."
        )


def _dedup(triggers: pd.DataFrame, policy: str) -> pd.DataFrame:
    if policy == "all_rows":
        return triggers
    if policy == "first_per_selection":
        return triggers.sort_values("captured_at").groupby(SELECTION_KEY, as_index=False).head(1)
    if policy == "per_episode":
        return triggers[triggers["is_episode_start"]]
    raise ValueError(f"dedup_policy desconocida: {policy!r}. Opciones: {DEDUP_POLICIES}")


def _mark_episode_starts(frame: pd.DataFrame, above: pd.Series) -> pd.Series:
    """True en la primera fila de cada racha continua por encima del umbral.

    Una ventana que se cierra y se vuelve a abrir son dos oportunidades distintas; los
    polls seguidos dentro de la misma ventana son la misma oportunidad vista dos veces.
    """
    ordered = frame.assign(_above=above.values).sort_values(SELECTION_KEY + ["captured_at"])
    previous = ordered.groupby(SELECTION_KEY)["_above"].shift(fill_value=False)
    starts = ordered["_above"] & ~previous.astype(bool)
    return starts.reindex(frame.index)


def detect(frame: pd.DataFrame, rule: DetectionRule) -> pd.DataFrame:
    """Marca como apuestas los snapshots donde la regla habría disparado.

    frame debe venir de detection_frame(): se rechaza cualquier columna de cierre.
    """
    _assert_blind_to_the_close(frame)

    eligible = frame
    if rule.books is not None:
        eligible = eligible[eligible["soft_book"].isin(rule.books)]
    if rule.markets is not None:
        eligible = eligible[eligible["market"].isin(rule.markets)]
    if rule.sports is not None:
        eligible = eligible[eligible["sport_key"].isin(rule.sports)]
    # Fuera la ráfaga de cierre: ahí la cuota soft ya casi es el precio de cierre.
    eligible = eligible[eligible["hours_to_commence"] >= rule.min_minutes_to_commence / 60]

    # NaN (sin Pinnacle completo en ese instante) nunca dispara: la comparación es False,
    # que es justo lo que queremos -- sin fair del instante no hay decisión posible.
    above = eligible["edge_live"] > rule.threshold
    eligible = eligible.assign(is_episode_start=_mark_episode_starts(eligible, above))

    return _dedup(eligible[above.values], rule.dedup_policy).drop(columns="is_episode_start")


def validate(bets: pd.DataFrame, mart: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Une el cierre a las apuestas ya decididas y devuelve (medibles, nº excluidas).

    Una apuesta cuyo evento no tiene un cierre de Pinnacle válido no se puede medir. Se
    excluye del CLV pero se cuenta y se reporta: descartarla en silencio inflaría el
    resultado con una selección que depende de qué eventos salieron bien capturados.
    """
    close_lane = mart[SNAPSHOT_KEY + ["clv", "is_valid_closing_benchmark"]]
    joined = bets.merge(close_lane, on=SNAPSHOT_KEY, how="left")

    measurable = joined[joined["is_valid_closing_benchmark"].fillna(False) & joined["clv"].notna()]
    return measurable.copy(), len(joined) - len(measurable)


BET_MEASURABLE = "medible"
BET_PENDING = "pendiente"
BET_NO_CLOSE = "sin cierre válido"

LEDGER_CLOSE_COLUMNS = [
    "clv",
    "is_valid_closing_benchmark",
    "pinnacle_closing_odds",
    "pinnacle_closing_last_update",
]

LEDGER_COLUMNS = [
    "estado",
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
    "pinnacle_live_odds",
    "pinnacle_live_fair_prob",
    "edge_live",
    "pinnacle_closing_odds",
    "closing_lag_min",
    "clv",
]


def bet_ledger(
    mart: pd.DataFrame, rule: DetectionRule, now: datetime | None = None
) -> pd.DataFrame:
    """Una fila por apuesta disparada: qué se vio, por qué disparó y en qué acabó.

    Sale de detect() y del mismo join que validate(), así que no puede discrepar del
    veredicto. Incluye las que no se pudieron medir, con el motivo: 'pendiente' si el
    partido aún no se ha jugado, 'sin cierre válido' si el cierre se capturó demasiado
    pronto. Distinguirlos importa porque se arreglan de forma distinta -- un N pequeño
    por gaps de captura se arregla capturando mejor, uno por falta de disparos no.
    """
    bets = detect(detection_frame(mart), rule)
    ledger = bets.merge(mart[SNAPSHOT_KEY + LEDGER_CLOSE_COLUMNS], on=SNAPSHOT_KEY, how="left")

    reference = pd.Timestamp(now if now is not None else datetime.now(UTC))
    if reference.tz is not None:
        reference = reference.tz_convert("UTC").tz_localize(None)

    measurable = ledger["is_valid_closing_benchmark"].fillna(False) & ledger["clv"].notna()
    estado = pd.Series(BET_NO_CLOSE, index=ledger.index)
    estado[ledger["commence_time"] > reference] = BET_PENDING
    estado[measurable] = BET_MEASURABLE

    lag = ledger["commence_time"] - ledger["pinnacle_closing_last_update"]
    ledger = ledger.assign(estado=estado, closing_lag_min=lag.dt.total_seconds() / 60)
    return ledger.sort_values("captured_at")[LEDGER_COLUMNS].reset_index(drop=True)


def run_backtest(mart: pd.DataFrame, rule: DetectionRule) -> dict:
    """Ciclo entero: detectar, validar y resumir. Es el ÚNICO camino al veredicto.

    CLI y dashboard llaman aquí, así que no pueden enseñar números distintos para los
    mismos parámetros.
    """
    bets = detect(detection_frame(mart), rule)
    measurable, excluded = validate(bets, mart)
    summary = summarize_bets(measurable, n_rows=len(mart))
    summary["n_excluded"] = excluded
    return summary


SWEEP_THRESHOLDS = (0.0, 0.01, 0.02, 0.03, 0.05)


def _git_commit() -> str:
    """Hash del árbol con el que se produjo el veredicto; 'unknown' fuera de un repo."""
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return done.stdout.strip()


def run_record(rule: DetectionRule, summary: dict, is_primary: bool) -> dict:
    """Convierte un resumen en la fila de backtest_runs que lo hace re-derivable."""
    return {
        "run_at": datetime.now(UTC),
        "git_commit": _git_commit(),
        "rule_version": rule.version,
        "rule_params": json.dumps(asdict(rule), sort_keys=True),
        "is_primary_rule": is_primary,
        "n_rows": summary["n_rows"],
        "n_bets": summary["n_bets"],
        "n_events": summary["n_events"],
        "n_excluded": summary["n_excluded"],
        "mean_clv": summary["mean_clv"],
        "ci_low": summary["ci_low"],
        "ci_high": summary["ci_high"],
        "naive_ci_low": summary["naive_ci_low"],
        "naive_ci_high": summary["naive_ci_high"],
        "hit_rate": summary["hit_rate"],
        "by_book": json.dumps(summary["by_book"], sort_keys=True),
    }


def _pct(value: float | None) -> str:
    return "n/d" if value is None else f"{value * 100:+.2f}%"


def _log_summary(rule: DetectionRule, summary: dict) -> None:
    logger.info(
        "regla=%s umbral=%.3f dedup=%s lead_time>=%.0fmin",
        rule.version,
        rule.threshold,
        rule.dedup_policy,
        rule.min_minutes_to_commence,
    )
    logger.info(
        "n_rows=%d n_bets=%d n_events=%d excluidas_sin_cierre=%d",
        summary["n_rows"],
        summary["n_bets"],
        summary["n_events"],
        summary["n_excluded"],
    )
    logger.info(
        "CLV medio=%s  IC95 clusterizado=[%s, %s]  IC95 naive (sobreconfiado)=[%s, %s]  hit=%s",
        _pct(summary["mean_clv"]),
        _pct(summary["ci_low"]),
        _pct(summary["ci_high"]),
        _pct(summary["naive_ci_low"]),
        _pct(summary["naive_ci_high"]),
        _pct(summary["hit_rate"]),
    )
    for book in summary["by_book"]:
        logger.info(
            "  book=%-14s n_bets=%3d n_events=%3d clv=%s IC95=[%s, %s]",
            book["soft_book"],
            book["n_bets"],
            book["n_events"],
            _pct(book["mean_clv"]),
            _pct(book["ci_low"]),
            _pct(book["ci_high"]),
        )


_LEDGER_HEADER = (
    f"{'estado':<18}{'book':<13}{'T-h':>7}{'soft':>7}{'pinn':>7}"
    f"{'edge':>9}{'CLV':>9}  evento | outcome"
)


def _log_ledger(ledger: pd.DataFrame) -> None:
    """Listado auditable: cada apuesta con la comparación que la disparó y su desenlace."""
    logger.info("apuestas disparadas: %d", len(ledger))
    logger.info(_LEDGER_HEADER)
    for row in ledger.itertuples():
        logger.info(
            "%-18s%-13s%7.1f%7.2f%7.2f%9s%9s  %s-%s | %s",
            row.estado,
            row.soft_book,
            row.hours_to_commence,
            row.soft_odds,
            row.pinnacle_live_odds,
            _pct(row.edge_live),
            _pct(None if pd.isna(row.clv) else row.clv),
            row.home_team,
            row.away_team,
            row.outcome,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--threshold",
        type=float,
        help="Sobrescribe el umbral de la regla primaria. Marca el run como NO primario.",
    )
    parser.add_argument(
        "--dedup",
        choices=DEDUP_POLICIES,
        help="Sobrescribe la política de dedup. Marca el run como NO primario.",
    )
    parser.add_argument(
        "--sweep",
        action="store_true",
        help=f"Barrido de sensibilidad sobre {SWEEP_THRESHOLDS}. Ningún run es primario.",
    )
    parser.add_argument(
        "--no-record",
        action="store_true",
        help="No escribe en backtest_runs (exploración).",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_bets",
        help="Lista cada apuesta disparada: qué se vio, por qué disparó y en qué acabó.",
    )
    args = parser.parse_args(argv)

    load_dotenv()
    config = load_config()
    con = get_connection(config.db_path)
    mart = mart_rows(con)

    if mart.empty:
        logger.error("clv_snapshots vacía: ejecuta antes `python -m analysis.report`")
        con.close()
        return 1

    # Un run solo es primario si corre la regla tal cual está pre-registrada en
    # config.yaml. Cualquier override es sensibilidad, y mezclarlos convertiría el
    # barrido en una búsqueda del umbral que mejor sale.
    rule = config.primary_rule
    is_primary = not (args.sweep or args.threshold is not None or args.dedup is not None)
    if args.threshold is not None:
        rule = replace(rule, threshold=args.threshold)
    if args.dedup is not None:
        rule = replace(rule, dedup_policy=args.dedup)

    rules = [replace(rule, threshold=t) for t in SWEEP_THRESHOLDS] if args.sweep else [rule]
    for current in rules:
        summary = run_backtest(mart, current)
        _log_summary(current, summary)
        if args.list_bets:
            _log_ledger(bet_ledger(mart, current))
        if not args.no_record:
            append_backtest_run(con, run_record(current, summary, is_primary))

    con.close()
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    sys.exit(main())
