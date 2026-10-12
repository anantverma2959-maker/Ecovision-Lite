"""Chart-ready JSON payloads for the frontend dashboard.

This module only *shapes* data — it performs no science of its own. All
numbers come from the cleaned DataFrame produced by datasets.py, and all
summary numbers come from analysis.py.

Contract highlights (docs/API_CONTRACT.md):

* one ``labels`` array of ISO timestamps shared by every series;
* each series has a parallel ``data`` array where JSON ``null`` marks a
  missing measurement (a visible gap in the chart — never zero-filled);
* every series carries ``source`` ("real" or "simulated") so the frontend can
  badge fictional readings;
* ``summary_means`` gives per-location/dataset averages ready for bar charts.

Manim rendering lives separately in backend/manim_scenes.py so that this
module (and the whole API) never depends on Manim being installed.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from backend.analysis import METRICS, METRIC_LABELS, _metric_stats, _round
from backend.datasets import LoadedDataset

METRIC_UNITS = {
    "temperature_c": "°C",
    "aqi": "AQI",
    "humidity_pct": "%",
}

# Suggested colours so charts look consistent without frontend guesswork.
METRIC_COLORS = {
    "temperature_c": "#e4572e",
    "aqi": "#4b3f72",
    "humidity_pct": "#17bebb",
}

MISSING_NOTE = (
    "null marks a missing measurement; the chart should show a gap, "
    "never a zero."
)


def _contribution(
    loaded: LoadedDataset, df: pd.DataFrame, location_filter: str | None
) -> list[tuple[str, pd.DataFrame]]:
    """Split a filtered DataFrame into (location, rows) chart groups."""
    if len(df) == 0:
        return []
    if location_filter is not None and location_filter in set(df["location"]):
        groups = [(location_filter, df)]
    else:
        groups = [(str(name), part) for name, part in df.groupby("location")]
    return sorted(groups, key=lambda g: g[0])


def build_line_payload(
    primary: LoadedDataset,
    primary_df: pd.DataFrame,
    metrics: list[str],
    *,
    filters: dict[str, Any] | None = None,
    compared: list[tuple[LoadedDataset, pd.DataFrame]] | None = None,
) -> dict[str, Any]:
    """Line-chart payload: shared time labels + one series per group/metric.

    ``compared`` optionally holds extra (dataset, filtered-frame) pairs whose
    series are added to the same chart for comparison.
    """
    compared = compared or []
    contributions: list[tuple[LoadedDataset, str, pd.DataFrame]] = [
        (primary, location, group)
        for location, group in _contribution(primary, primary_df, filters.get("location") if filters else None)
    ]
    for loaded, df in compared:
        # Apply the location filter only where that location exists.
        location_filter = None
        if filters and filters.get("location") in set(df["location"]):
            location_filter = filters["location"]
        contributions.extend(
            (loaded, location, group)
            for location, group in _contribution(loaded, df, location_filter)
        )

    all_timestamps = sorted({ts for _, _, group in contributions for ts in group["timestamp"]})
    labels = [ts.isoformat() for ts in all_timestamps]
    index_of = {ts: position for position, ts in enumerate(all_timestamps)}

    series: list[dict[str, Any]] = []
    summary_means: list[dict[str, Any]] = []
    for loaded, location, group in contributions:
        for metric in metrics:
            data: list[float | None] = [None] * len(labels)
            for ts, value in zip(group["timestamp"], group[metric]):
                data[index_of[ts]] = None if pd.isna(value) else _round(value)
            series.append(
                {
                    "key": f"{loaded.id}|{location}|{metric}",
                    "dataset": loaded.id,
                    "source": loaded.kind,
                    "location": location,
                    "metric": metric,
                    "metric_label": METRIC_LABELS[metric],
                    "unit": METRIC_UNITS[metric],
                    "color": METRIC_COLORS[metric],
                    "label": f"{METRIC_LABELS[metric]} · {location} · {loaded.name}",
                    "data": data,
                }
            )
            stats = _metric_stats(group[metric])
            summary_means.append(
                {
                    "dataset": loaded.id,
                    "source": loaded.kind,
                    "location": location,
                    "metric": metric,
                    "metric_label": METRIC_LABELS[metric],
                    "unit": METRIC_UNITS[metric],
                    "mean": stats["mean"],
                    "count": stats["count"],
                    "min": stats["min"],
                    "max": stats["max"],
                }
            )

    datasets_meta = [{"id": primary.id, "name": primary.name, "kind": primary.kind}]
    seen = {primary.id}
    for loaded, _, _ in contributions:
        if loaded.id not in seen:
            seen.add(loaded.id)
            datasets_meta.append({"id": loaded.id, "name": loaded.name, "kind": loaded.kind})

    notes = [MISSING_NOTE]
    if any(item["kind"] == "simulated" for item in datasets_meta):
        notes.append(
            "Series from datasets marked 'simulated' are fictional generated "
            "readings, not real measurements."
        )
    if not labels:
        notes.append("No records match the selected filters.")

    return {
        "chart_type": "line",
        "labels": labels,
        "series": series,
        "summary_means": summary_means,
        "datasets": datasets_meta,
        "metrics": list(metrics),
        "filters": filters or {},
        "empty": not labels,
        "notes": notes,
    }


def build_comparison_payload(
    frames: list[tuple[LoadedDataset, pd.DataFrame]], metric: str
) -> dict[str, Any]:
    """Bar-chart payload comparing one metric across datasets/locations."""
    categories: list[dict[str, Any]] = []
    for loaded, df in frames:
        for location, group in sorted(
            ((str(n), p) for n, p in df.groupby("location")), key=lambda g: g[0]
        ):
            stats = _metric_stats(group[metric])
            if stats["count"] == 0:
                continue
            categories.append(
                {
                    "label": f"{location} · {loaded.name}",
                    "dataset": loaded.id,
                    "source": loaded.kind,
                    "location": location,
                    "mean": stats["mean"],
                    "count": stats["count"],
                }
            )
    return {
        "chart_type": "bar",
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "unit": METRIC_UNITS[metric],
        "categories": categories,
        "note": (
            "Bars show averages of valid readings only. Differences are "
            "descriptive and do not establish a cause."
        ),
        "empty": not categories,
    }
