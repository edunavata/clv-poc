"""Estadística de las apuestas detectadas, respetando que NO son independientes.

Las apuestas que dispara una regla vienen apelotonadas en pocos eventos: snapshots del
mismo partido separados por minutos, outcomes del mismo mercado ligados entre sí, y
varios books moviéndose sobre la misma línea. Tratar cada fila como una observación
independiente estrecha el intervalo de confianza por un factor cercano a la raíz del
número de filas por evento, y convierte ruido en "significancia".

Por eso todo se mide en dos etapas: primero se colapsa cada evento a un número (su CLV
medio), y después se remuestrean EVENTOS con reemplazo. El N efectivo que se reporta es
el número de eventos, no el de filas.

Módulo puro: pandas y numpy, sin DB ni Streamlit, para que el CLI y el dashboard usen
exactamente las mismas funciones y no puedan dar números distintos.
"""

import numpy as np
import pandas as pd

Z_95 = 1.96
DEFAULT_RESAMPLES = 10_000
DEFAULT_SEED = 20260810


def per_event_means(bets: pd.DataFrame) -> pd.DataFrame:
    """Colapsa cada evento a una observación: su CLV medio y cuántas apuestas aporta."""
    return (
        bets.groupby("event_id", as_index=False)
        .agg(clv=("clv", "mean"), n_bets=("clv", "size"))
        .sort_values("event_id", ignore_index=True)
    )


def naive_ci(values: pd.Series) -> tuple[float | None, float | None]:
    """IC normal al 95% tratando cada fila como independiente.

    Solo se calcula para enseñarlo AL LADO del clusterizado: es el intervalo que uno
    obtendría por descuido, y la diferencia entre ambos es la medida de cuánto engaña.
    """
    values = values.dropna()
    if len(values) < 2:
        return (None, None)
    stderr = values.std(ddof=1) / np.sqrt(len(values))
    return (values.mean() - Z_95 * stderr, values.mean() + Z_95 * stderr)


def cluster_bootstrap_ci(
    bets: pd.DataFrame,
    alpha: float = 0.05,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = DEFAULT_SEED,
) -> tuple[float | None, float | None]:
    """IC percentil remuestreando eventos completos con reemplazo.

    Con un solo evento devuelve (None, None): no hay variación entre clusters que
    remuestrear, y un intervalo de anchura cero se leería como certeza absoluta.

    La semilla es fija y explícita para que un veredicto se pueda re-derivar igual.
    """
    means = per_event_means(bets)["clv"].to_numpy()
    if len(means) < 2:
        return (None, None)

    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(means), size=(resamples, len(means)))
    boot_means = means[draws].mean(axis=1)
    low, high = np.quantile(boot_means, [alpha / 2, 1 - alpha / 2])
    return (float(low), float(high))


def _book_summary(bets: pd.DataFrame) -> list[dict]:
    rows = []
    for book, group in bets.groupby("soft_book", sort=True):
        low, high = cluster_bootstrap_ci(group)
        rows.append(
            {
                "soft_book": book,
                "n_bets": len(group),
                "n_events": group["event_id"].nunique(),
                "mean_clv": float(group["clv"].mean()),
                "ci_low": low,
                "ci_high": high,
            }
        )
    return rows


def summarize_bets(bets: pd.DataFrame, n_rows: int) -> dict:
    """Resumen de un backtest: los tres recuentos, el CLV medio y ambos intervalos.

    n_rows (snapshots evaluados), n_bets (decisiones tras dedup) y n_events (N efectivo)
    se reportan por separado a propósito: confundirlos es exactamente el error que hacía
    parecer que había 168 apuestas donde había 168 observaciones.

    Sin apuestas, mean_clv es None y no 0: cero apuestas no es "la regla empata", es que
    la regla no dispara y no hay nada que medir.
    """
    if bets.empty:
        return {
            "n_rows": n_rows,
            "n_bets": 0,
            "n_events": 0,
            "mean_clv": None,
            "ci_low": None,
            "ci_high": None,
            "naive_ci_low": None,
            "naive_ci_high": None,
            "hit_rate": None,
            "by_book": [],
        }

    low, high = cluster_bootstrap_ci(bets)
    naive_low, naive_high = naive_ci(bets["clv"])
    return {
        "n_rows": n_rows,
        "n_bets": len(bets),
        "n_events": int(bets["event_id"].nunique()),
        "mean_clv": float(bets["clv"].mean()),
        "ci_low": low,
        "ci_high": high,
        "naive_ci_low": naive_low,
        "naive_ci_high": naive_high,
        "hit_rate": float((bets["clv"] > 0).mean()),
        "by_book": _book_summary(bets),
    }
