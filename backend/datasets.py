"""Dataset registry, loading, and validation for EcoVision Lite.

Only dataset IDs listed in ``data/datasets.json`` are reachable through the
API.  API clients never supply filesystem paths: the registry maps a safe ID
to a *relative* CSV path which is resolved and checked against the data root,
so ``..``, absolute paths, and symlinks escaping the data folder are rejected.

Cleaning rules (documented in docs/API_CONTRACT.md):

* required columns must exist, otherwise the dataset is rejected;
* timestamps must parse as ISO 8601, otherwise the row is skipped and counted;
* numeric cells are coerced to numbers; unparseable text becomes *missing*
  (NaN) and is counted — never replaced with 0;
* values outside physically plausible ranges are treated as invalid, reported,
  and set to missing — never replaced with 0;
* duplicate (timestamp, location) records are reported and the first is kept;
* every problem found is listed in the data-quality report.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# Agreed CSV schema (docs/API_CONTRACT.md)
REQUIRED_COLUMNS = ["timestamp", "location", "temperature_c", "aqi", "humidity_pct"]
NUMERIC_COLUMNS = ["temperature_c", "aqi", "humidity_pct"]

# Sanity bounds used to flag impossible values (see docs/API_CONTRACT.md).
PLAUSIBLE_RANGES: dict[str, tuple[float, float]] = {
    "temperature_c": (-40.0, 55.0),
    "aqi": (0.0, 500.0),
    "humidity_pct": (0.0, 100.0),
}

# Dataset IDs must be simple tokens: no "/", ".", "..", spaces, etc.
DATASET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
VALID_KINDS = {"real", "simulated"}


# ---------------------------------------------------------------------------
# Errors — each maps onto an HTTP status in app.py
# ---------------------------------------------------------------------------
class DatasetError(Exception):
    """Base class for dataset problems."""

    status_code = 500
    code = "dataset_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class DatasetNotFound(DatasetError):
    """Unknown (or path-like) dataset ID supplied by the client."""

    status_code = 404
    code = "dataset_not_found"


class DatasetConfigError(DatasetError):
    """Registry entry is invalid or its file is missing — server-side."""

    status_code = 500
    code = "dataset_config_error"


class DatasetSchemaError(DatasetError):
    """A registered CSV does not follow the agreed schema — server-side."""

    status_code = 500
    code = "dataset_schema_error"


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
def default_data_root() -> Path:
    """The project's data/ directory (two levels up from backend/)."""
    return Path(__file__).resolve().parents[1] / "data"


def _resolve_root(data_root: Path | None) -> Path:
    root = Path(data_root) if data_root is not None else default_data_root()
    return root.expanduser().resolve()


def _validate_entry(entry: Any, position: int) -> dict[str, Any]:
    where = f"datasets.json entry #{position}"
    if not isinstance(entry, dict):
        raise DatasetConfigError(f"{where} must be a JSON object.")

    dataset_id = entry.get("id")
    if not isinstance(dataset_id, str) or not DATASET_ID_RE.match(dataset_id):
        raise DatasetConfigError(
            f"{where}: 'id' must match {DATASET_ID_RE.pattern!r} (got {dataset_id!r})."
        )

    kind = entry.get("kind")
    if kind not in VALID_KINDS:
        raise DatasetConfigError(
            f"{where} ({dataset_id}): 'kind' must be one of {sorted(VALID_KINDS)} (got {kind!r})."
        )

    rel_file = entry.get("file")
    if not isinstance(rel_file, str) or not rel_file:
        raise DatasetConfigError(f"{where} ({dataset_id}): 'file' must be a non-empty string.")
    pure = Path(rel_file)
    if pure.is_absolute() or ".." in pure.parts:
        raise DatasetConfigError(
            f"{where} ({dataset_id}): 'file' must be a relative path inside the data folder."
        )

    return {
        "id": dataset_id,
        "kind": kind,
        "file": rel_file,
        "name": str(entry.get("name", dataset_id)),
        "description": str(entry.get("description", "")),
    }


def load_registry(data_root: Path | None = None) -> list[dict[str, Any]]:
    """Read and validate data/datasets.json. Returns validated entries."""
    root = _resolve_root(data_root)
    registry_path = root / "datasets.json"
    if not registry_path.is_file():
        raise DatasetConfigError(f"Dataset registry not found: {registry_path}")

    try:
        raw = json.loads(registry_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetConfigError(f"datasets.json is not valid JSON: {exc}") from exc

    entries = raw.get("datasets") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise DatasetConfigError("datasets.json must contain a 'datasets' list.")

    seen: set[str] = set()
    validated: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        item = _validate_entry(entry, index)
        if item["id"] in seen:
            raise DatasetConfigError(f"Duplicate dataset id in registry: {item['id']!r}.")
        seen.add(item["id"])
        validated.append(item)
    return validated


def get_dataset_entry(dataset_id: str, data_root: Path | None = None) -> dict[str, Any]:
    """Look up a registry entry by ID.

    Path-like inputs (``../``, ``/etc/passwd``) simply do not match any
    registered ID, so they raise DatasetNotFound (HTTP 404) without ever
    touching the filesystem.
    """
    if not isinstance(dataset_id, str) or not DATASET_ID_RE.match(dataset_id):
        raise DatasetNotFound(f"Unknown dataset id: {dataset_id!r}.")
    for entry in load_registry(data_root):
        if entry["id"] == dataset_id:
            return entry
    raise DatasetNotFound(f"Unknown dataset id: {dataset_id!r}.")


def resolve_csv_path(entry: dict[str, Any], data_root: Path | None = None) -> Path:
    """Resolve a registry entry's relative file path inside the data root."""
    root = _resolve_root(data_root)
    candidate = (root / entry["file"]).resolve()
    if not candidate.is_relative_to(root):
        raise DatasetConfigError(
            f"Dataset {entry['id']!r} resolves outside the data folder; refusing to load."
        )
    if not candidate.is_file():
        raise DatasetConfigError(
            f"Dataset {entry['id']!r}: file not found at {candidate}. "
            "Ask the data engineer to add it or fix datasets.json."
        )
    return candidate


# ---------------------------------------------------------------------------
# Reading & cleaning
# ---------------------------------------------------------------------------
def _parse_timestamps(series: pd.Series) -> pd.Series:
    """Parse timestamps per element; unparseable values become NaT."""
    text = series.astype(str).str.strip().replace("", np.nan)
    try:
        return pd.to_datetime(text, errors="coerce", format="mixed")
    except (TypeError, ValueError):  # older/newer pandas without format="mixed"
        return pd.to_datetime(text, errors="coerce")


def _clean(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Turn a raw string DataFrame into a cleaned one plus a quality report."""
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
    if missing_cols:
        raise DatasetSchemaError(
            "CSV does not follow the agreed schema; missing column(s): "
            + ", ".join(missing_cols)
            + f". Required: {', '.join(REQUIRED_COLUMNS)}."
        )

    total_rows = len(raw)
    df = raw.copy()

    timestamps = _parse_timestamps(df["timestamp"])
    locations = df["location"].astype(str).str.strip()

    numeric: dict[str, pd.Series] = {}
    missing_values: dict[str, int] = {}
    invalid_values: dict[str, int] = {}
    out_of_range_values: dict[str, int] = {}

    for column in NUMERIC_COLUMNS:
        text = df[column].astype(str).str.strip()
        converted = pd.to_numeric(text.replace("", np.nan), errors="coerce")

        missing_values[column] = int((text == "").sum())
        # Cell had text but could not be read as a number.
        invalid_values[column] = int(((text != "") & converted.isna()).sum())

        low, high = PLAUSIBLE_RANGES[column]
        bad_mask = converted.notna() & ((converted < low) | (converted > high))
        out_of_range_values[column] = int(bad_mask.sum())
        converted = converted.mask(bad_mask)  # -> NaN, never 0

        numeric[column] = converted

    clean = pd.DataFrame(
        {
            "timestamp": timestamps,
            "location": locations,
            **numeric,
        }
    )

    rows_dropped: dict[str, int] = {}
    rows_dropped["unparseable_timestamp"] = int(timestamps.isna().sum())
    clean = clean[timestamps.notna()]

    rows_dropped["missing_location"] = int((clean["location"] == "").sum())
    clean = clean[clean["location"] != ""]

    dup_mask = clean.duplicated(subset=["timestamp", "location"], keep="first")
    rows_dropped["duplicate_record"] = int(dup_mask.sum())
    clean = clean[~dup_mask]

    clean = clean.sort_values(["timestamp", "location"], kind="stable").reset_index(drop=True)

    used = len(clean)
    start = clean["timestamp"].min() if used else pd.NaT
    end = clean["timestamp"].max() if used else pd.NaT

    issues: list[str] = []
    if total_rows == 0:
        issues.append("Dataset contains no records (empty file).")
    for label, count in rows_dropped.items():
        if count:
            issues.append(
                {
                    "unparseable_timestamp": f"{count} row(s) skipped: timestamp could not be parsed.",
                    "missing_location": f"{count} row(s) skipped: location is empty.",
                    "duplicate_record": f"{count} duplicate record(s) removed (same timestamp + location).",
                }[label]
            )
    for column in NUMERIC_COLUMNS:
        if missing_values[column]:
            issues.append(
                f"{column}: {missing_values[column]} missing value(s) — left blank, never replaced with 0."
            )
        if invalid_values[column]:
            issues.append(
                f"{column}: {invalid_values[column]} non-numeric value(s) treated as missing."
            )
        if out_of_range_values[column]:
            issues.append(
                f"{column}: {out_of_range_values[column]} value(s) outside "
                f"{PLAUSIBLE_RANGES[column]} treated as invalid."
            )

    quality: dict[str, Any] = {
        "rows_read": total_rows,
        "rows_used": used,
        "rows_dropped": rows_dropped,
        "missing_values": missing_values,
        "invalid_values": invalid_values,
        "out_of_range_values": out_of_range_values,
        "date_range": {
            "start": None if pd.isna(start) else start.isoformat(),
            "end": None if pd.isna(end) else end.isoformat(),
        },
        "locations": sorted(clean["location"].unique().tolist()) if used else [],
        "issues": issues,
    }
    return clean, quality


def load_csv(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Read a CSV file and clean it. Raises DatasetSchemaError on bad schema."""
    try:
        raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        raise DatasetSchemaError(f"{path.name} is empty (no header row).") from exc
    except OSError as exc:
        raise DatasetConfigError(f"Could not read {path.name}: {exc}") from exc
    return _clean(raw)


# ---------------------------------------------------------------------------
# Public loading API
# ---------------------------------------------------------------------------
@dataclass
class LoadedDataset:
    """A registered dataset after loading and cleaning."""

    id: str
    name: str
    kind: str  # "real" | "simulated"
    description: str
    path: Path
    df: pd.DataFrame
    quality: dict[str, Any]

    @property
    def locations(self) -> list[str]:
        return list(self.quality["locations"])


def load_dataset(dataset_id: str, data_root: Path | None = None) -> LoadedDataset:
    """Load a registered dataset by ID (never by filesystem path)."""
    entry = get_dataset_entry(dataset_id, data_root)
    path = resolve_csv_path(entry, data_root)
    df, quality = load_csv(path)
    return LoadedDataset(
        id=entry["id"],
        name=entry["name"],
        kind=entry["kind"],
        description=entry["description"],
        path=path,
        df=df,
        quality=quality,
    )


def dataset_summary_meta(loaded: LoadedDataset) -> dict[str, Any]:
    """Public metadata for one dataset (/api/datasets)."""
    return {
        "id": loaded.id,
        "name": loaded.name,
        "kind": loaded.kind,
        "description": loaded.description,
        "status": "ok",
        "rows": int(loaded.quality["rows_used"]),
        "locations": loaded.locations,
        "date_range": loaded.quality["date_range"],
        "columns": list(REQUIRED_COLUMNS),
        "data_quality": {
            "rows_read": loaded.quality["rows_read"],
            "rows_dropped": loaded.quality["rows_dropped"],
            "missing_values": sum(loaded.quality["missing_values"].values()),
            "issues": loaded.quality["issues"],
        },
    }


def list_datasets(data_root: Path | None = None) -> list[dict[str, Any]]:
    """Metadata for every registered dataset.

    A broken/unavailable file does not break the whole listing: that entry is
    reported with status "unavailable" and an explanation instead.
    """
    listing: list[dict[str, Any]] = []
    for entry in load_registry(data_root):
        try:
            loaded = load_dataset(entry["id"], data_root)
        except DatasetError as exc:
            listing.append(
                {
                    "id": entry["id"],
                    "name": entry["name"],
                    "kind": entry["kind"],
                    "description": entry["description"],
                    "status": "unavailable",
                    "error": exc.message,
                }
            )
        else:
            listing.append(dataset_summary_meta(loaded))
    return listing
