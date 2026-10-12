"""Tests for dataset registry, loading, validation and data-quality reports."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend import datasets as ds
from backend.tests.conftest import CLEAN_CSV, write_data_root


# ---------------------------------------------------------------------------
# Registry & path safety
# ---------------------------------------------------------------------------
def test_registry_lists_registered_datasets(clean_data_root: Path) -> None:
    entries = ds.load_registry(clean_data_root)
    assert [e["id"] for e in entries] == ["clean"]
    assert entries[0]["kind"] == "simulated"


def test_unknown_dataset_id_raises_not_found(clean_data_root: Path) -> None:
    with pytest.raises(ds.DatasetNotFound) as exc:
        ds.load_dataset("does_not_exist", clean_data_root)
    assert exc.value.status_code == 404


@pytest.mark.parametrize("bad_id", ["../../etc/passwd", "/etc/passwd", "a/b", "..", "a.b", ""])
def test_path_like_ids_are_rejected_without_touching_filesystem(
    bad_id: str, clean_data_root: Path
) -> None:
    """IDs with path characters must never resolve — 404, not traversal."""
    with pytest.raises(ds.DatasetNotFound):
        ds.load_dataset(bad_id, clean_data_root)


def test_registry_rejects_absolute_file_paths(tmp_path: Path) -> None:
    root = write_data_root(
        tmp_path / "data",
        {"simulated/clean.csv": CLEAN_CSV},
        [{"id": "evil", "kind": "simulated", "file": "/etc/passwd", "name": "x"}],
    )
    with pytest.raises(ds.DatasetConfigError):
        ds.load_registry(root)


def test_registry_rejects_parent_traversal_in_file(tmp_path: Path) -> None:
    root = write_data_root(
        tmp_path / "data",
        {"simulated/clean.csv": CLEAN_CSV},
        [{"id": "evil", "kind": "simulated", "file": "../outside.csv", "name": "x"}],
    )
    with pytest.raises(ds.DatasetConfigError):
        ds.load_registry(root)


def test_registry_rejects_bad_kind(tmp_path: Path) -> None:
    root = write_data_root(
        tmp_path / "data",
        {"simulated/clean.csv": CLEAN_CSV},
        [{"id": "weird", "kind": "fiction", "file": "simulated/clean.csv", "name": "x"}],
    )
    with pytest.raises(ds.DatasetConfigError):
        ds.load_registry(root)


def test_resolve_refuses_symlink_escaping_data_root(tmp_path: Path) -> None:
    outside = tmp_path / "secret.csv"
    outside.write_text(CLEAN_CSV, encoding="utf-8")
    root = write_data_root(
        tmp_path / "data", {}, [{"id": "link", "kind": "real", "file": "link.csv", "name": "x"}]
    )
    (root / "link.csv").symlink_to(outside)
    entry = ds.get_dataset_entry("link", root)
    with pytest.raises(ds.DatasetConfigError):
        ds.resolve_csv_path(entry, root)


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------
def test_missing_required_column_is_reported(tmp_path: Path) -> None:
    broken = "timestamp,location,temperature_c\n2025-01-01T00:00:00,North,20\n"
    root = write_data_root(
        tmp_path / "data",
        {"simulated/broken.csv": broken},
        [{"id": "broken", "kind": "simulated", "file": "simulated/broken.csv", "name": "x"}],
    )
    with pytest.raises(ds.DatasetSchemaError) as exc:
        ds.load_dataset("broken", root)
    assert "aqi" in exc.value.message and "humidity_pct" in exc.value.message


def test_header_only_csv_does_not_crash(tmp_path: Path) -> None:
    root = write_data_root(
        tmp_path / "data",
        {"simulated/empty.csv": ",".join(ds.REQUIRED_COLUMNS) + "\n"},
        [{"id": "empty", "kind": "simulated", "file": "simulated/empty.csv", "name": "x"}],
    )
    loaded = ds.load_dataset("empty", root)
    assert loaded.quality["rows_read"] == 0
    assert loaded.quality["rows_used"] == 0
    assert loaded.quality["date_range"] == {"start": None, "end": None}
    assert loaded.quality["issues"]  # explains the empty dataset


# ---------------------------------------------------------------------------
# Cleaning & data-quality reporting (dirty fixture has known contents)
# ---------------------------------------------------------------------------
def test_dirty_dataset_quality_counts(dirty_data_root: Path) -> None:
    loaded = ds.load_dataset("dirty", dirty_data_root)
    quality = loaded.quality

    assert quality["rows_read"] == 9
    assert quality["rows_dropped"]["unparseable_timestamp"] == 1
    assert quality["rows_dropped"]["missing_location"] == 1
    assert quality["rows_dropped"]["duplicate_record"] == 1
    assert quality["rows_used"] == 6

    assert quality["missing_values"]["humidity_pct"] == 1  # empty cell
    assert quality["missing_values"]["aqi"] == 1
    assert quality["invalid_values"]["temperature_c"] == 1  # "abc"
    assert quality["out_of_range_values"]["humidity_pct"] == 1  # 150%
    assert len(quality["issues"]) >= 5  # every problem is explained


def test_missing_and_invalid_values_are_nan_not_zero(dirty_data_root: Path) -> None:
    loaded = ds.load_dataset("dirty", dirty_data_root)
    df = loaded.df

    # "abc" temperature row: value must be NaN, never 0.
    bad_temp = df.loc[df["timestamp"] == pd.Timestamp("2025-01-03T08:00:00"), "temperature_c"]
    assert len(bad_temp) == 1 and bool(bad_temp.isna().all())

    # 150% humidity row: treated as invalid -> NaN, never clamped to 0.
    bad_hum = df.loc[df["timestamp"] == pd.Timestamp("2025-01-05T08:00:00"), "humidity_pct"]
    assert len(bad_hum) == 1 and bool(bad_hum.isna().all())

    # Missing aqi stays NaN as well.
    bad_aqi = df.loc[df["timestamp"] == pd.Timestamp("2025-01-04T08:00:00"), "aqi"]
    assert len(bad_aqi) == 1 and bool(bad_aqi.isna().all())

    # No numeric column was silently zero-filled anywhere.
    for column in ds.NUMERIC_COLUMNS:
        assert not ((df[column] == 0) & df[column].isna()).any()


def test_duplicates_removed_first_kept(dirty_data_root: Path) -> None:
    loaded = ds.load_dataset("dirty", dirty_data_root)
    dup_time = loaded.df[loaded.df["timestamp"] == pd.Timestamp("2025-01-02T08:00:00")]
    assert len(dup_time) == 1
    # First occurrence (empty humidity) is the one kept.
    assert bool(dup_time["humidity_pct"].isna().all())


def test_clean_dataset_has_no_issues(clean_data_root: Path) -> None:
    loaded = ds.load_dataset("clean", clean_data_root)
    assert loaded.quality["rows_read"] == 5
    assert loaded.quality["rows_used"] == 5
    assert loaded.quality["issues"] == []
    assert loaded.locations == ["North", "South"]


def test_dataframe_sorted_by_timestamp(clean_data_root: Path) -> None:
    loaded = ds.load_dataset("clean", clean_data_root)
    assert loaded.df["timestamp"].is_monotonic_increasing


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------
def test_list_datasets_reports_unavailable_files(tmp_path: Path) -> None:
    root = write_data_root(
        tmp_path / "data",
        {"simulated/good.csv": CLEAN_CSV},
        [
            {"id": "good", "kind": "simulated", "file": "simulated/good.csv", "name": "Good"},
            {"id": "missing", "kind": "real", "file": "real/nope.csv", "name": "Missing"},
        ],
    )
    listing = ds.list_datasets(root)
    by_id = {item["id"]: item for item in listing}
    assert by_id["good"]["status"] == "ok"
    assert by_id["good"]["rows"] == 5
    assert by_id["missing"]["status"] == "unavailable"
    assert "not found" in by_id["missing"]["error"]


def test_list_datasets_on_real_project_registry() -> None:
    """The shipped registry must be valid and load successfully."""
    listing = ds.list_datasets()  # default data root
    assert listing, "shipped datasets.json should register at least one dataset"
    assert all(item["status"] == "ok" for item in listing)
    assert all(item["kind"] == "simulated" for item in listing)
