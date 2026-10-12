"""Statistics, filtering, comparisons and explainable insights.

Every rule and threshold used for trends, anomalies and comparisons is
exported as a module constant and documented in docs/API_CONTRACT.md so the
analysis can be explained and defended during the viva.

Important honesty rules baked into this module:

* missing measurements are never replaced with 0 — statistics are computed
  only over valid (non-missing) values and the counts are always reported;
* anomalies are *flagged with the rule that flagged them*, not diagnosed;
* correlations are reported as association only — never as causation;
* every insight carries ``source`` ("real" or "simulated") so fictional
  readings are never presented as actual measurements.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

import pandas as pd

from backend.datasets import NUMERIC_COLUMNS, PLAUSIBLE_RANGES, LoadedDataset

# The three chartable metrics of the agreed schema.
METRICS = ["temperature_c", "aqi", "humidity_pct"]

METRIC_LABELS = {
    "temperature_c": "Temperature (°C)",
    "aqi": "Air Quality Index (AQI)",
    "humidity_pct": "Humidity (%)",
}

# ---------------------------------------------------------------------------
# Documented analysis rules (mirrored in docs/API_CONTRACT.md)
# ---------------------------------------------------------------------------
# Trend: compare the mean of the first 20% of readings with the mean of the
# last 20% (at least MIN_SEGMENT_READINGS readings each). The change counts
# as "rising"/"falling" only when it reaches the metric's threshold.
SEGMENT_FRACTION = 0.2
MIN_SEGMENT_READINGS = 5
TREND_THRESHOLDS: dict[str, dict[str, Any]] = {
    "aqi": {"threshold": 10.0, "unit": "AQI points"},
    "temperature_c": {"threshold": 1.0, "unit": "°C"},
    "humidity_pct": {"threshold": 5.0, "unit": "humidity points"},
}

# Anomaly: Tukey interquartile-range fences — a reading is flagged when it
# lies below Q1 - 1.5*IQR or above Q3 + 1.5*IQR. Needs ANOMALY_MIN_READINGS
# valid readings, otherwise the result is "not enough data".
IQR_FACTOR = 1.5
ANOMALY_MIN_READINGS = 8

# Correlation needs at least this many complete pairs to be reported.
CORRELATION_MIN_PAIRS = 10

DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

CAUSATION_CAVEAT = (
    "Association only: correlation does not prove causation. "
    "No causal claim is made."
)


class AnalysisError(Exception):
    """Invalid client-side input for analysis endpoints (HTTP 400)."""

    status_code = 400
    code = "invalid_request"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _round(value: Any) -> float | None:
    """Round for JSON output; None/NaN becomes JSON null."""
    if value is None:
        return None
    number = float(value)
    if pd.isna(number):
        return None
    return round(number, 3)


def validate_metric(metric: str) -> str:
    if metric not in METRICS:
        raise AnalysisError(
            f"Unknown metric {metric!r}. Allowed: {', '.join(METRICS)}."
        )
    return metric


def validate_metrics(metrics: list[str]) -> list[str]:
    if not metrics:
        raise AnalysisError("At least one metric must be requested.")
    for metric in metrics:
        validate_metric(metric)
    # preserve order, remove duplicates
    return list(dict.fromkeys(metrics))


def _parse_date(value: str, name: str) -> pd.Timestamp:
    """Strict ISO 8601 parsing — loose formats like 31-12-2024 are rejected."""
    if not isinstance(value, str):
        raise AnalysisError(f"Invalid {name} date {value!r}.")
    try:
        parsed = dt.datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise AnalysisError(
            f"Invalid {name} date {value!r}. Use ISO format, e.g. 2025-01-31 "
            "or 2025-01-31T08:00:00."
        ) from exc
    return pd.Timestamp(parsed)


def filter_dataframe(
    df: pd.DataFrame,
    *,
    location: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply location / date-range filters. Returns (filtered df, filters used).

    ``end`` given as a plain date (YYYY-MM-DD) is inclusive of that whole day.
    """
    out = df
    applied: dict[str, Any] = {"location": location, "start": start, "end": end}

    if location is not None:
        available = sorted(df["location"].unique().tolist()) if len(df) else []
        if location not in available:
            raise AnalysisError(
                f"Location {location!r} not found in this dataset. "
                f"Available: {', '.join(available) if available else '(none)'}."
            )
        out = out[out["location"] == location]

    if start is not None:
        start_ts = _parse_date(start, "start")
        applied["start"] = start_ts.isoformat()
        out = out[out["timestamp"] >= start_ts]

    if end is not None:
        end_ts = _parse_date(end, "end")
        if DATE_ONLY_RE.match(end):
            end_ts = end_ts + pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
        applied["end"] = end_ts.isoformat()
        out = out[out["timestamp"] <= end_ts]

    if start is not None and end is not None:
        if _parse_date(start, "start") > _parse_date(end, "end"):
            raise AnalysisError("start date must not be after end date.")

    applied["records_matched"] = int(len(out))
    return out.reset_index(drop=True), applied


# ---------------------------------------------------------------------------
# Descriptive statistics
# ---------------------------------------------------------------------------
def _metric_stats(series: pd.Series) -> dict[str, Any]:
    valid = series.dropna()
    count = int(valid.size)
    if count == 0:
        return {
            "count": 0,
            "missing": int(series.isna().sum()),
            "mean": None,
            "min": None,
            "max": None,
            "median": None,
            "std": None,
            "p25": None,
            "p75": None,
        }
    return {
        "count": count,
        "missing": int(series.isna().sum()),
        "mean": _round(valid.mean()),
        "min": _round(valid.min()),
        "max": _round(valid.max()),
        "median": _round(valid.median()),
        # Sample standard deviation (ddof=1); undefined for a single reading.
        "std": _round(valid.std(ddof=1)) if count > 1 else None,
        "p25": _round(valid.quantile(0.25)),
        "p75": _round(valid.quantile(0.75)),
    }


def descriptive_stats(df: pd.DataFrame) -> dict[str, Any]:
    """Averages, minimums, maximums, counts — never counting missing as 0."""
    empty = len(df) == 0
    if empty:
        date_range = {"start": None, "end": None}
        locations: list[str] = []
    else:
        date_range = {
            "start": df["timestamp"].min().isoformat(),
            "end": df["timestamp"].max().isoformat(),
        }
        locations = sorted(df["location"].unique().tolist())

    return {
        "empty": empty,
        "record_count": int(len(df)),
        "date_range": date_range,
        "locations": locations,
        "metrics": {metric: _metric_stats(df[metric]) for metric in METRICS},
        "note": (
            "Statistics use valid readings only; missing measurements are "
            "excluded and reported under 'missing', never replaced with 0."
        ),
    }


# ---------------------------------------------------------------------------
# Comparisons
# ---------------------------------------------------------------------------
def compare_locations(df: pd.DataFrame, metric: str) -> dict[str, Any]:
    """Compare per-location averages of one metric inside a dataset."""
    validate_metric(metric)
    groups: list[dict[str, Any]] = []
    for name, part in df.groupby("location"):
        stats = _metric_stats(part[metric])
        if stats["count"] == 0:
            continue
        groups.append(
            {"location": str(name), "mean": stats["mean"], "count": stats["count"]}
        )
    groups.sort(key=lambda g: (-float("-inf") if g["mean"] is None else -g["mean"]))

    means = [g["mean"] for g in groups if g["mean"] is not None]
    difference = _round(max(means) - min(means)) if len(means) >= 2 else None
    return {
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "groups": groups,
        "max_mean_difference": difference,
        "note": (
            "Difference of averages between locations in the selected period. "
            "Descriptive only — it does not explain why the values differ."
        ),
    }


def compare_datasets(
    df_a: pd.DataFrame,
    label_a: str,
    source_a: str,
    df_b: pd.DataFrame,
    label_b: str,
    source_b: str,
    metric: str,
) -> dict[str, Any]:
    """Compare the average of one metric between two datasets."""
    validate_metric(metric)
    stats_a = _metric_stats(df_a[metric])
    stats_b = _metric_stats(df_b[metric])

    difference: float | None = None
    percent: float | None = None
    if stats_a["mean"] is not None and stats_b["mean"] is not None:
        difference = _round(stats_a["mean"] - stats_b["mean"])
        if stats_b["mean"] != 0:
            percent = _round((stats_a["mean"] - stats_b["mean"]) / abs(stats_b["mean"]) * 100)

    return {
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "groups": [
            {
                "label": label_a,
                "source": source_a,
                "mean": stats_a["mean"],
                "count": stats_a["count"],
            },
            {
                "label": label_b,
                "source": source_b,
                "mean": stats_b["mean"],
                "count": stats_b["count"],
            },
        ],
        "difference_a_minus_b": difference,
        "percent_difference": percent,
        "note": (
            "Difference of averages for the selected period. If one side is "
            "simulated data, this compares scenarios — not measurements. "
            "Descriptive only; no causal claim."
        ),
    }


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------
def detect_trend(df: pd.DataFrame, metric: str) -> dict[str, Any]:
    """Compare the first 20% of readings with the last 20% (see thresholds)."""
    validate_metric(metric)
    rule = TREND_THRESHOLDS[metric]
    threshold = float(rule["threshold"])

    valid = df[["timestamp", metric]].dropna().sort_values("timestamp")
    records = int(len(valid))

    base: dict[str, Any] = {
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "threshold": threshold,
        "threshold_unit": rule["unit"],
        "records_used": records,
        "rule": (
            f"Mean of the last {int(SEGMENT_FRACTION * 100)}% of readings is "
            f"compared with the mean of the first {int(SEGMENT_FRACTION * 100)}% "
            f"(at least {MIN_SEGMENT_READINGS} readings each). A change of at "
            f"least ±{threshold:g} {rule['unit']} counts as rising/falling; "
            "smaller changes are reported as stable."
        ),
    }

    needed = 2 * MIN_SEGMENT_READINGS
    if records < needed:
        base.update(
            {
                "direction": "insufficient_data",
                "detail": f"Only {records} valid reading(s); at least {needed} are required.",
            }
        )
        return base

    segment = max(MIN_SEGMENT_READINGS, int(records * SEGMENT_FRACTION))
    segment = min(segment, records // 2)
    first_mean = float(valid[metric].iloc[:segment].mean())
    last_mean = float(valid[metric].iloc[-segment:].mean())
    change = last_mean - first_mean
    if first_mean != 0:
        percent_change: float | None = _round(change / abs(first_mean) * 100)
    else:
        percent_change = None

    if change >= threshold:
        direction = "rising"
    elif change <= -threshold:
        direction = "falling"
    else:
        direction = "stable"

    base.update(
        {
            "direction": direction,
            "first_segment_mean": _round(first_mean),
            "last_segment_mean": _round(last_mean),
            "absolute_change": _round(change),
            "percent_change": percent_change,
            "segment_size": segment,
        }
    )
    return base


# ---------------------------------------------------------------------------
# Anomalies
# ---------------------------------------------------------------------------
def detect_anomalies(df: pd.DataFrame, metric: str) -> dict[str, Any]:
    """Flag readings outside Tukey's interquartile-range fences."""
    validate_metric(metric)
    low, high = PLAUSIBLE_RANGES[metric]
    rule_text = (
        f"Tukey fences: values below Q1 - {IQR_FACTOR}*IQR or above "
        f"Q3 + {IQR_FACTOR}*IQR are flagged. Absolute sanity bounds "
        f"{low:g}..{high:g} are applied earlier during data cleaning."
    )
    valid = df[["timestamp", "location", metric]].dropna(subset=[metric])
    records = int(len(valid))

    if records < ANOMALY_MIN_READINGS:
        return {
            "metric": metric,
            "metric_label": METRIC_LABELS[metric],
            "rule": rule_text,
            "records_used": records,
            "count": None,
            "reason": (
                f"Only {records} valid reading(s); at least "
                f"{ANOMALY_MIN_READINGS} are required for quartile-based detection."
            ),
            "examples": [],
        }

    q1 = float(valid[metric].quantile(0.25))
    q3 = float(valid[metric].quantile(0.75))
    iqr = q3 - q1
    lower = q1 - IQR_FACTOR * iqr
    upper = q3 + IQR_FACTOR * iqr

    flagged = valid[(valid[metric] < lower) | (valid[metric] > upper)]
    examples = [
        {
            "timestamp": row["timestamp"].isoformat(),
            "location": str(row["location"]),
            "value": _round(row[metric]),
            "side": "above_upper_fence" if row[metric] > upper else "below_lower_fence",
        }
        for _, row in flagged.head(5).iterrows()
    ]
    return {
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "rule": rule_text,
        "records_used": records,
        "lower_fence": _round(lower),
        "upper_fence": _round(upper),
        "count": int(len(flagged)),
        "examples": examples,
        "note": (
            "A flagged value is unusual for this dataset — it is not proof of "
            "an error or an environmental event."
        ),
    }


# ---------------------------------------------------------------------------
# Correlation
# ---------------------------------------------------------------------------
def correlation(df: pd.DataFrame, metric_a: str, metric_b: str) -> dict[str, Any]:
    """Pearson correlation coefficient, reported as association only."""
    validate_metric(metric_a)
    validate_metric(metric_b)
    pairs = df[[metric_a, metric_b]].dropna()
    used = int(len(pairs))

    result: dict[str, Any] = {
        "pair": [metric_a, metric_b],
        "pairs_used": used,
        "note": CAUSATION_CAVEAT,
    }
    if used < CORRELATION_MIN_PAIRS or pairs[metric_a].nunique() < 2 or pairs[metric_b].nunique() < 2:
        result.update(
            {
                "pearson_r": None,
                "reason": (
                    f"Need at least {CORRELATION_MIN_PAIRS} complete pairs with "
                    "variation; only " + str(used) + " available."
                ),
            }
        )
        return result

    result["pearson_r"] = _round(pairs[metric_a].corr(pairs[metric_b]))
    return result


# ---------------------------------------------------------------------------
# Insight generation (transparent, rule-based)
# ---------------------------------------------------------------------------
def _insight(
    kind: str,
    title: str,
    detail: str,
    *,
    metric: str | None = None,
    data: dict[str, Any] | None = None,
    rule: str = "",
) -> dict[str, Any]:
    return {
        "type": kind,
        "metric": metric,
        "title": title,
        "detail": detail,
        "data": data or {},
        "rule": rule,
    }


def generate_insights(
    loaded: LoadedDataset,
    filtered: pd.DataFrame,
    *,
    compare: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build the list of explainable insights for /api/insights.

    ``compare`` is an optional result from ``compare_datasets`` (real vs
    simulated or dataset vs dataset).
    """
    source = loaded.kind
    insights: list[dict[str, Any]] = []

    if len(filtered) == 0:
        insights.append(
            _insight(
                "data_quality",
                "No records match the selected filters",
                "The dataset was loaded successfully, but the requested "
                "location/date range contains no readings. Broaden the range "
                "or remove the location filter.",
                data={"rows_in_dataset": int(len(loaded.df))},
                rule="Empty result set is reported explicitly instead of being padded with zeros.",
            )
        )
        return insights

    # 1. Trends per metric
    for metric in METRICS:
        trend = detect_trend(filtered, metric)
        if trend["direction"] == "insufficient_data":
            continue
        detail = (
            f"{METRIC_LABELS[metric]} moved from an average of "
            f"{trend['first_segment_mean']} in the first part of the period to "
            f"{trend['last_segment_mean']} in the last part "
            f"({trend['absolute_change']:+} {trend['threshold_unit']}, "
            f"{trend['percent_change']}%), which counts as '{trend['direction']}' "
            f"under the ±{trend['threshold']:g} {trend['threshold_unit']} threshold."
        )
        insights.append(
            _insight(
                "trend",
                f"{METRIC_LABELS[metric]} is {trend['direction']}",
                detail,
                metric=metric,
                data=trend,
                rule=trend["rule"],
            )
        )

    # 2. Anomalies per metric (only when something was flagged)
    for metric in METRICS:
        anomalies = detect_anomalies(filtered, metric)
        if not anomalies["count"]:
            continue
        examples = ", ".join(
            f"{e['value']} at {e['location']} ({e['timestamp'][:10]})"
            for e in anomalies["examples"]
        )
        insights.append(
            _insight(
                "anomaly",
                f"{anomalies['count']} unusual {METRIC_LABELS[metric]} reading(s)",
                f"{anomalies['count']} reading(s) fell outside the quartile "
                f"fences [{anomalies['lower_fence']}, {anomalies['upper_fence']}]. "
                f"Examples: {examples}. A flagged value is unusual for this "
                "dataset — not proof of an error or event.",
                metric=metric,
                data=anomalies,
                rule=anomalies["rule"],
            )
        )

    # 3. Location comparison (only when the dataset covers several locations)
    locations = sorted(filtered["location"].unique().tolist())
    if len(locations) > 1:
        for metric in METRICS:
            comparison = compare_locations(filtered, metric)
            if len(comparison["groups"]) < 2:
                continue
            highest = comparison["groups"][0]
            lowest = comparison["groups"][-1]
            insights.append(
                _insight(
                    "comparison",
                    f"{METRIC_LABELS[metric]} differs between locations",
                    f"{highest['location']} averages {highest['mean']} while "
                    f"{lowest['location']} averages {lowest['mean']} "
                    f"(difference {comparison['max_mean_difference']}). "
                    "This is a descriptive difference for the selected period "
                    "and does not explain a cause.",
                    metric=metric,
                    data=comparison,
                    rule=comparison["note"],
                )
            )

    # 4. Real vs simulated / dataset vs dataset comparison
    if compare is not None:
        groups = compare["groups"]
        insights.append(
            _insight(
                "comparison",
                f"{compare['metric_label']}: {groups[0]['label']} vs {groups[1]['label']}",
                f"Average {compare['metric_label']} is {groups[0]['mean']} for "
                f"{groups[0]['label']} ({groups[0]['source']}) and "
                f"{groups[1]['mean']} for {groups[1]['label']} "
                f"({groups[1]['source']}) — a difference of "
                f"{compare['difference_a_minus_b']}. "
                "If one side is simulated, this compares a scenario with "
                "another dataset, not two measurements.",
                metric=compare["metric"],
                data=compare,
                rule=compare["note"],
            )
        )

    # 5. Association between temperature and AQI (never causation)
    corr = correlation(filtered, "temperature_c", "aqi")
    if corr.get("pearson_r") is not None:
        insights.append(
            _insight(
                "correlation",
                f"Temperature and AQI association (r = {corr['pearson_r']})",
                f"Pearson r = {corr['pearson_r']} over {corr['pairs_used']} "
                f"complete pairs. {CAUSATION_CAVEAT}",
                metric="aqi",
                data=corr,
                rule="Pearson correlation on complete pairs only "
                f"(minimum {CORRELATION_MIN_PAIRS} pairs).",
            )
        )

    # 6. Data-quality transparency
    issues = loaded.quality["issues"]
    if issues:
        insights.append(
            _insight(
                "data_quality",
                f"{len(issues)} data-quality note(s) for this dataset",
                "See the 'data_quality' field of /api/summary for the full "
                "list. Missing or invalid readings were excluded from the "
                "statistics above and never replaced with 0.",
                data={"issues": issues},
                rule="Every dropped or excluded record is counted and reported.",
            )
        )

    # Always make the provenance explicit.
    for insight in insights:
        insight["source"] = source
    return insights
