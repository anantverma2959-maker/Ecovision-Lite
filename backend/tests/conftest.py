"""Shared pytest fixtures: sys.path setup and sample data roots."""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Make `import backend.*` work no matter where pytest is invoked from.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import pytest

from backend.datasets import REQUIRED_COLUMNS

# A hand-written CSV with *known* problems so tests can assert exact counts.
#
# row 1: ok
# row 2: humidity missing (empty cell)
# row 3: duplicate of row 2 (same timestamp + location)
# row 4: temperature "abc" -> invalid numeric
# row 5: aqi missing
# row 6: humidity 150 -> out of range, treated as invalid
# row 7: timestamp "not-a-date" -> skipped
# row 8: location empty -> skipped
# row 9: ok
#
# Expected: rows_read=9, rows_used=6 (9 - bad timestamp - bad location - 1 dup)
DIRTY_CSV = """timestamp,location,temperature_c,aqi,humidity_pct
2025-01-01T08:00:00,North,20.0,100,50
2025-01-02T08:00:00,North,22.0,110,
2025-01-02T08:00:00,North,22.0,110,55
2025-01-03T08:00:00,South,abc,120,60
2025-01-04T08:00:00,South,25.0,,70
2025-01-05T08:00:00,North,21.0,90,150
not-a-date,North,20.0,100,50
2025-01-06T08:00:00,,23.0,95,55
2025-01-07T08:00:00,South,24.0,105,65
"""

# A small, completely valid dataset for calculation tests.
CLEAN_CSV = """timestamp,location,temperature_c,aqi,humidity_pct
2025-01-01T08:00:00,North,10.0,100,40
2025-01-02T08:00:00,North,20.0,150,60
2025-01-03T08:00:00,North,30.0,200,80
2025-01-04T08:00:00,South,15.0,120,50
2025-01-05T08:00:00,South,25.0,180,70
"""


def write_data_root(root: Path, files: dict[str, str], datasets: list[dict]) -> Path:
    """Create a data root with CSV files and a datasets.json registry."""
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / "datasets.json").write_text(
        json.dumps({"schema_version": 1, "datasets": datasets}, indent=2),
        encoding="utf-8",
    )
    return root


@pytest.fixture
def dirty_data_root(tmp_path: Path) -> Path:
    return write_data_root(
        tmp_path / "data",
        {"simulated/dirty.csv": DIRTY_CSV, "simulated/clean.csv": CLEAN_CSV},
        [
            {"id": "dirty", "kind": "simulated", "file": "simulated/dirty.csv",
             "name": "Dirty fixture", "description": "CSV with known quality problems."},
            {"id": "clean", "kind": "simulated", "file": "simulated/clean.csv",
             "name": "Clean fixture", "description": "Valid fixture."},
        ],
    )


@pytest.fixture
def clean_data_root(tmp_path: Path) -> Path:
    return write_data_root(
        tmp_path / "data",
        {"simulated/clean.csv": CLEAN_CSV},
        [{"id": "clean", "kind": "simulated", "file": "simulated/clean.csv",
          "name": "Clean fixture", "description": "Valid fixture."}],
    )


def make_frame(rows: list[tuple]) -> pd.DataFrame:
    """Build a cleaned-format DataFrame from (timestamp, location, temp, aqi, hum) tuples."""
    return pd.DataFrame(
        rows, columns=["timestamp", "location", *REQUIRED_COLUMNS[2:]]
    ).assign(timestamp=lambda d: pd.to_datetime(d["timestamp"]))
