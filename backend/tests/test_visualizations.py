"""Tests for chart-ready payload builders (labels, series, nulls, JSON safety)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from backend import datasets as ds
from backend import visualizations as viz
from backend.tests.conftest import CLEAN_CSV, DIRTY_CSV, make_frame, write_data_root


def load(root: Path, dataset_id: str):
    return ds.load_dataset(dataset_id, root)


@pytest.fixture
def both_datasets(tmp_path: Path) -> Path:
    return write_data_root(
        tmp_path / "data",
        {"simulated/clean.csv": CLEAN_CSV, "simulated/dirty.csv": DIRTY_CSV},
        [
            {"id": "clean", "kind": "simulated", "file": "simulated/clean.csv",
             "name": "Clean fixture", "description": ""},
            {"id": "dirty", "kind": "simulated", "file": "simulated/dirty.csv",
             "name": "Dirty fixture", "description": ""},
        ],
    )


def test_line_payload_alignment(both_datasets: Path) -> None:
    loaded = load(both_datasets, "clean")
    payload = viz.build_line_payload(
        loaded, loaded.df, ["temperature_c", "aqi"], filters={"location": None}
    )

    labels = payload["labels"]
    assert len(labels) == 5
    # 2 locations x 2 metrics
    assert len(payload["series"]) == 4
    for series in payload["series"]:
        assert len(series["data"]) == len(labels), "series must align with labels"
        assert series["source"] == "simulated"
        assert series["unit"] in {"°C", "AQI", "%"}
        assert series["metric"] in {"temperature_c", "aqi"}


def test_location_filter_limits_series(both_datasets: Path) -> None:
    loaded = load(both_datasets, "clean")
    payload = viz.build_line_payload(
        loaded, loaded.df, ["aqi"], filters={"location": "North"}
    )
    assert len(payload["series"]) == 1
    assert payload["series"][0]["location"] == "North"


def test_missing_values_become_json_null_not_zero(both_datasets: Path) -> None:
    loaded = load(both_datasets, "dirty")
    payload = viz.build_line_payload(
        loaded, loaded.df, ["humidity_pct"], filters={"location": "North"}
    )
    data = payload["series"][0]["data"]
    assert None in data, "missing humidity must appear as a gap (null)"
    assert 0 not in data, "missing measurements must never be zero-filled"
    # Payload must survive straight JSON encoding (numpy types would fail here).
    encoded = json.dumps(payload)
    assert "null" in encoded


def test_compared_dataset_series_join_same_labels(tmp_path: Path) -> None:
    df_a = make_frame(
        [
            ("2025-01-01T08:00:00", "North", 10.0, 100, 40),
            ("2025-01-02T08:00:00", "North", 20.0, 150, 60),
        ]
    )
    df_b = make_frame(
        [
            ("2025-01-02T08:00:00", "South", 15.0, 120, 50),
            ("2025-01-03T08:00:00", "South", 25.0, 180, 70),
        ]
    )
    root = write_data_root(
        tmp_path / "data",
        {"simulated/a.csv": df_a.to_csv(index=False),
         "real/b.csv": df_b.to_csv(index=False)},
        [
            {"id": "a", "kind": "simulated", "file": "simulated/a.csv", "name": "A"},
            {"id": "b", "kind": "real", "file": "real/b.csv", "name": "B"},
        ],
    )
    loaded_a, loaded_b = load(root, "a"), load(root, "b")
    payload = viz.build_line_payload(
        loaded_a,
        loaded_a.df,
        ["aqi"],
        filters={"location": None},
        compared=[(loaded_b, loaded_b.df)],
    )

    # Union of both datasets' timestamps: 01-01, 01-02, 01-03
    assert len(payload["labels"]) == 3
    assert len(payload["series"]) == 2
    sources = {s["source"] for s in payload["series"]}
    assert sources == {"simulated", "real"}
    for series in payload["series"]:
        assert len(series["data"]) == 3
    # Dataset A has no reading on 01-03 -> gap, not zero.
    series_a = next(s for s in payload["series"] if s["dataset"] == "a")
    assert series_a["data"][2] is None
    # Real/simulated datasets are listed for the frontend to badge.
    kinds = {d["id"]: d["kind"] for d in payload["datasets"]}
    assert kinds == {"a": "simulated", "b": "real"}
    assert any("simulated" in note for note in payload["notes"])


def test_summary_means_ready_for_bar_charts(both_datasets: Path) -> None:
    loaded = load(both_datasets, "clean")
    payload = viz.build_line_payload(
        loaded, loaded.df, ["aqi"], filters={"location": None}
    )
    means = {
        (m["location"], m["metric"]): m["mean"] for m in payload["summary_means"]
    }
    assert means[("North", "aqi")] == 150.0  # (100+150+200)/3
    assert means[("South", "aqi")] == 150.0  # (120+180)/2
    assert all(m["count"] > 0 for m in payload["summary_means"])


def test_empty_filter_result_does_not_crash(both_datasets: Path) -> None:
    loaded = load(both_datasets, "clean")
    empty = loaded.df.iloc[0:0]
    payload = viz.build_line_payload(
        loaded, empty, ["aqi", "temperature_c", "humidity_pct"], filters={}
    )
    assert payload["empty"] is True
    assert payload["labels"] == []
    assert payload["series"] == []
    json.dumps(payload)  # still valid JSON


def test_comparison_payload_bars(tmp_path: Path) -> None:
    df = make_frame(
        [
            ("2025-01-01T08:00:00", "North", 10.0, 100, 40),
            ("2025-01-02T08:00:00", "South", 20.0, 200, 60),
        ]
    )
    root = write_data_root(
        tmp_path / "data",
        {"simulated/x.csv": df.to_csv(index=False)},
        [{"id": "x", "kind": "simulated", "file": "simulated/x.csv", "name": "X"}],
    )
    loaded = load(root, "x")
    payload = viz.build_comparison_payload([(loaded, loaded.df)], "aqi")
    assert payload["chart_type"] == "bar"
    labels = {c["location"]: c["mean"] for c in payload["categories"]}
    assert labels == {"North": 100.0, "South": 200.0}
    json.dumps(payload)
