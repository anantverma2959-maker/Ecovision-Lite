"""Generate the fictional simulated CSV datasets for EcoVision Lite.

This script exists only to bootstrap demo data so the team can develop and
test the backend before the data engineer (Person 3) supplies real readings.

Everything written here is FICTIONAL. Files produced by this script are stored
under data/simulated/ and are always registered with "kind": "simulated".

Usage (from the project root):

    python -m backend.tools.generate_simulated_data

The output is deterministic (fixed random seed), so re-running produces the
same CSV files.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

# data/ is two levels up from backend/tools/
DATA_ROOT = Path(__file__).resolve().parents[2] / "data"

SEED = 42
START = pd.Timestamp("2025-01-01")
END = pd.Timestamp("2025-06-30")
SCHEMA = ["timestamp", "location", "temperature_c", "aqi", "humidity_pct"]

# Out-of-range values are never generated on purpose; they are injected by
# tests instead. A small amount of missing humidity is injected below so the
# team can see how gaps are reported rather than filled with 0.


def _daily_index() -> pd.DatetimeIndex:
    return pd.date_range(START, END, freq="D")


def _temperature(rng: np.random.Generator, days: int, base: float, swing: float) -> np.ndarray:
    """Gentle seasonal curve + daily noise (fictional, not a climate model)."""
    t = np.arange(days)
    seasonal = swing * np.sin(2 * math.pi * (t - 30) / 365)
    noise = rng.normal(0, 1.6, days)
    return np.round(base + seasonal + noise, 1)


def _aqi(rng: np.random.Generator, days: int, base: float) -> np.ndarray:
    """Random walk with occasional pollution spikes (fictional)."""
    steps = rng.normal(0, 6, days)
    walk = np.cumsum(steps)
    walk -= walk.mean()
    spikes = np.zeros(days)
    spike_days = rng.choice(days, size=max(1, days // 25), replace=False)
    spikes[spike_days] = rng.uniform(25, 60, size=spike_days.size)
    values = base + walk * 0.8 + spikes
    return np.round(np.clip(values, 15, 260), 0)


def _humidity(rng: np.random.Generator, days: int, base: float) -> np.ndarray:
    t = np.arange(days)
    seasonal = 8 * np.sin(2 * math.pi * (t + 60) / 365)
    noise = rng.normal(0, 5, days)
    return np.round(np.clip(base + seasonal + noise, 20, 98), 1)


def _frame(location: str, rng: np.random.Generator, *, temp_base: float,
           aqi_base: float, hum_base: float, missing_humidity_pct: float = 0.0) -> pd.DataFrame:
    days = len(_daily_index())
    df = pd.DataFrame(
        {
            "timestamp": _daily_index().strftime("%Y-%m-%dT08:00:00"),
            "location": location,
            "temperature_c": _temperature(rng, days, temp_base, swing=7.0),
            "aqi": _aqi(rng, days, aqi_base),
            "humidity_pct": _humidity(rng, days, hum_base),
        }
    )
    if missing_humidity_pct > 0:
        n_missing = int(days * missing_humidity_pct)
        rows = rng.choice(days, size=n_missing, replace=False)
        df.loc[rows, "humidity_pct"] = np.nan  # writes as an empty CSV cell
    return df[SCHEMA]


def main() -> None:
    rng = np.random.default_rng(SEED)

    # Two locations inside one dataset, so location comparison works.
    city = pd.concat(
        [
            _frame("North District", rng, temp_base=25.0, aqi_base=95.0, hum_base=58.0,
                   missing_humidity_pct=0.02),
            _frame("South District", rng, temp_base=28.0, aqi_base=78.0, hum_base=66.0),
        ],
        ignore_index=True,
    )

    lakeside = _frame("Lakeside", rng, temp_base=23.0, aqi_base=60.0, hum_base=72.0)

    out_dir = DATA_ROOT / "simulated"
    out_dir.mkdir(parents=True, exist_ok=True)
    city_path = out_dir / "city_monitor_simulated.csv"
    lakeside_path = out_dir / "lakeside_monitor_simulated.csv"
    city.to_csv(city_path, index=False)
    lakeside.to_csv(lakeside_path, index=False)

    print(f"Wrote {city_path} ({len(city)} rows)")
    print(f"Wrote {lakeside_path} ({len(lakeside)} rows)")


if __name__ == "__main__":
    main()
