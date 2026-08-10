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

import pandas as pd

from config import DetectionRule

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
