"""Transformaciones pandas puras para el dashboard.

Sin Streamlit, sin Altair y sin DB: DataFrames entran, DataFrames salen,
para que cada shaping sea testable sin levantar la UI.
"""

import numpy as np
import pandas as pd

# Buckets de horas hasta el kickoff. El edge de las soft books puede depender
# de a qué distancia del cierre se captura el precio.
HOUR_BUCKET_EDGES = [0, 1, 3, 6, 12, 24, float("inf")]
HOUR_BUCKET_LABELS = ["0-1h", "1-3h", "3-6h", "6-12h", "12-24h", "24h+"]

# z para un intervalo de confianza del 95% sobre la media (aprox normal).
Z_95 = 1.96

SAMPLE_TARGET = 100


def _add_ci(df: pd.DataFrame) -> pd.DataFrame:
    """Añade stderr y ci_low/ci_high (95%) a un frame con avg_clv, std_clv, n.

    stddev_samp con n=1 devuelve NULL en DuckDB; el CI queda NaN y el chart
    simplemente no pinta la barra de error.
    """
    df = df.copy()
    df["stderr"] = df["std_clv"] / np.sqrt(df["n"])
    df["ci_low"] = df["avg_clv"] - Z_95 * df["stderr"]
    df["ci_high"] = df["avg_clv"] + Z_95 * df["stderr"]
    return df


def book_stats_frame(stats: pd.DataFrame) -> pd.DataFrame:
    """Stats por book (de clv_stats_by_book) con intervalo de confianza 95%."""
    return _add_ci(stats)


def bucket_hours(values: pd.DataFrame) -> pd.DataFrame:
    """Agrega CLVs individuales (de clv_values) por bucket de horas al kickoff x book.

    Devuelve columnas: bucket (categoría ordenada), soft_book, n, avg_clv,
    std_clv, stderr, ci_low, ci_high.
    """
    df = values.copy()
    df["bucket"] = pd.cut(
        df["hours_to_commence"],
        bins=HOUR_BUCKET_EDGES,
        labels=HOUR_BUCKET_LABELS,
        right=False,
    )
    grouped = (
        df.groupby(["bucket", "soft_book"], observed=True)["clv"]
        .agg(n="count", avg_clv="mean", std_clv="std")
        .reset_index()
    )
    return _add_ci(grouped)


CLV_HISTOGRAM_BINS = 40


def clv_histogram(values: pd.DataFrame, bins: int = CLV_HISTOGRAM_BINS) -> pd.DataFrame:
    """Cuenta CLVs por bin y book.

    El binning se hace aquí y no en Vega porque el frame crudo son ~75k filas: mandarlas
    al navegador para que las agregue en cliente cuelga la página. Bins compartidos entre
    books para que las barras se puedan apilar y comparar.

    Devuelve: soft_book, bin_start, bin_end, bin_mid, n.
    """
    if values.empty:
        return pd.DataFrame(columns=["soft_book", "bin_start", "bin_end", "bin_mid", "n"])

    edges = np.histogram_bin_edges(values["clv"].to_numpy(), bins=bins)
    binned = pd.cut(values["clv"], bins=edges, include_lowest=True)
    counts = (
        values.assign(_bin=binned)
        .groupby(["soft_book", "_bin"], observed=True)
        .size()
        .reset_index(name="n")
    )
    intervals = pd.IntervalIndex(counts["_bin"])
    return counts.assign(
        bin_start=intervals.left,
        bin_end=intervals.right,
        bin_mid=intervals.mid,
    ).drop(columns="_bin")


def clv_box_stats(values: pd.DataFrame) -> pd.DataFrame:
    """Resumen de cinco números por book, con bigotes de Tukey.

    Mismo motivo que clv_histogram: los cuartiles se calculan sobre las 75k filas una vez
    aquí, y al navegador solo viajan cinco números por book.

    Los bigotes acaban en el dato real más lejano dentro de 1.5·IQR (no en la valla), que
    es la convención del boxplot que sustituye. Los outliers no se pintan: dibujarlos
    devolvería el frame entero al navegador, que es justo lo que se quiere evitar.
    """
    rows = []
    for book, group in values.groupby("soft_book", observed=True):
        clv = group["clv"].dropna()
        if clv.empty:
            continue
        q1, median, q3 = clv.quantile([0.25, 0.50, 0.75])
        fence = 1.5 * (q3 - q1)
        inside = clv[(clv >= q1 - fence) & (clv <= q3 + fence)]
        rows.append(
            {
                "soft_book": book,
                "q1": q1,
                "median": median,
                "q3": q3,
                "low": inside.min(),
                "high": inside.max(),
                "n": len(clv),
            }
        )
    return pd.DataFrame(rows)


def detect_gaps(
    timestamps: pd.DataFrame, expected_interval_hours: dict[str, float]
) -> pd.DataFrame:
    """Gaps de captura por sport: huecos > 2x el intervalo de poll esperado.

    timestamps: frame (sport_key, captured_at) de poll_timestamps.
    expected_interval_hours: sport_key -> poll_interval_hours de config.yaml;
    sports sin entrada usan el peor intervalo conocido (conservador).
    """
    fallback = max(expected_interval_hours.values(), default=3.0)
    out = []
    for sport, group in timestamps.groupby("sport_key"):
        threshold = 2 * expected_interval_hours.get(sport, fallback)
        ts = group["captured_at"].sort_values().reset_index(drop=True)
        deltas = ts.diff().dt.total_seconds() / 3600
        for i in np.flatnonzero(deltas > threshold):
            out.append(
                {
                    "sport_key": sport,
                    "gap_start": ts[i - 1],
                    "gap_end": ts[i],
                    "gap_hours": round(deltas[i], 1),
                }
            )
    return pd.DataFrame(out, columns=["sport_key", "gap_start", "gap_end", "gap_hours"])


def heatmap_frame(polls: pd.DataFrame, expected_per_day: dict[str, float]) -> pd.DataFrame:
    """Prepara el frame del heatmap día x sport con días vacíos materializados a 0.

    Sin este relleno, los días sin captura no existen como filas y los gaps
    quedan invisibles en el chart. Rango: del primer día de captura de cada
    sport hasta el último día global.
    """
    if polls.empty:
        return polls.assign(ratio=pd.Series(dtype=float))
    df = polls.copy()
    df["day"] = pd.to_datetime(df["day"])
    last_day = df["day"].max()
    filled = []
    for sport, group in df.groupby("sport_key"):
        days = pd.date_range(group["day"].min(), last_day, freq="D")
        base = pd.DataFrame({"day": days, "sport_key": sport})
        merged = base.merge(group, on=["day", "sport_key"], how="left")
        merged[["polls", "rows"]] = merged[["polls", "rows"]].fillna(0).astype(int)
        filled.append(merged)
    out = pd.concat(filled, ignore_index=True)
    expected = out["sport_key"].map(expected_per_day)
    out["ratio"] = np.where(expected > 0, out["polls"] / expected, np.nan)
    return out


def sample_progress(growth: pd.DataFrame) -> dict:
    """Resumen del tracker de muestra: N actual y % hacia SAMPLE_TARGET."""
    if growth.empty:
        return {"n": 0, "target": SAMPLE_TARGET, "pct": 0.0}
    n = int(growth["cumulative_n"].iloc[-1])
    return {"n": n, "target": SAMPLE_TARGET, "pct": min(n / SAMPLE_TARGET, 1.0)}


# Nº mínimo de eventos (N EFECTIVO, no de filas) para que un intervalo signifique algo.
# Bajo por debajo de esto el bootstrap por eventos remuestrea siempre los mismos pocos
# clusters y el intervalo se estrecha por falta de variedad, no por evidencia.
MIN_EVENTS_FOR_VERDICT = 30

VERDICT_EDGE = "edge"
VERDICT_INCONCLUSIVE = "inconclusive"
VERDICT_NOT_CAPTURABLE = "not_capturable"
VERDICT_NO_BETS = "no_bets"


def verdict(summary: dict, min_events: int = MIN_EVENTS_FOR_VERDICT) -> dict:
    """Traduce el resumen de un backtest a veredicto con su texto.

    Tres estados de verdad, más el caso de que la regla no dispare. El estado negativo
    dice "no capturable a esta cadencia", nunca "no existe edge": con muestreo cada 3h
    no se puede distinguir un mercado eficiente de una ventana que se abre y se cierra
    entre dos polls. Afirmar lo segundo sería una conclusión que los datos no sostienen.
    """
    n_events = summary.get("n_events") or 0
    if summary.get("n_bets", 0) == 0:
        return {
            "state": VERDICT_NO_BETS,
            "headline": "La regla no dispara",
            "detail": (
                "Ningún snapshot capturado cumple la regla. No hay nada que medir: "
                "no es un resultado negativo, es ausencia de observaciones."
            ),
        }

    low, high = summary.get("ci_low"), summary.get("ci_high")
    if n_events < min_events or low is None:
        return {
            "state": VERDICT_INCONCLUSIVE,
            "headline": f"Inconcluso: solo {n_events} eventos",
            "detail": (
                f"El N efectivo son eventos, no filas ({summary['n_bets']} apuestas en "
                f"{n_events} eventos). Por debajo de {min_events} eventos el intervalo "
                "no distingue señal de ruido. Seguir capturando."
            ),
        }
    if low > 0:
        return {
            "state": VERDICT_EDGE,
            "headline": "Edge detectable a esta cadencia",
            "detail": (
                f"El intervalo clusterizado por evento queda entero por encima de 0 "
                f"[{low:+.2%}, {high:+.2%}]."
            ),
        }
    if high < 0:
        return {
            "state": VERDICT_NOT_CAPTURABLE,
            "headline": "No capturable a esta cadencia",
            "detail": (
                f"El intervalo queda entero por debajo de 0 [{low:+.2%}, {high:+.2%}]. "
                "Con muestreo cada 3h no se puede separar 'no hay edge' de 'la ventana "
                "se abre y se cierra entre dos polls'."
            ),
        }
    return {
        "state": VERDICT_INCONCLUSIVE,
        "headline": "Inconcluso: el intervalo cruza 0",
        "detail": (
            f"[{low:+.2%}, {high:+.2%}] contiene el 0, así que los datos son "
            "compatibles tanto con edge como sin él."
        ),
    }
