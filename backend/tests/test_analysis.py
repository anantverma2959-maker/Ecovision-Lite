"""Tests for statistics, filtering, comparisons, trends, anomalies, insights."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend import analysis as an
from backend import datasets as ds
from backend.tests.conftest import CLEAN_CSV, make_frame, write_data_root


def clean_df() -> pd.DataFrame:
    """The CLEAN_CSV fixture as a cleaned DataFrame."""
    return make_frame(
        [
            ("2025-01-01T08:00:00", "North", 10.0, 100, 40),
            ("2025-01-02T08:00:00", "North", 20.0, 150, 60),
            ("2025-01-03T08:00:00", "North", 30.0, 200, 80),
            ("2025-01-04T08:00:00", "South", 15.0, 120, 50),
            ("2025-01-05T08:00:00", "South", 25.0, 180, 70),
        ]
    )


# ---------------------------------------------------------------------------
# descriptive_stats
# ---------------------------------------------------------------------------
def test_descriptive_stats_values() -> None:
    stats = an.descriptive_stats(clean_df())
    assert stats["record_count"] == 5
    assert stats["empty"] is False
    temp = stats["metrics"]["temperature_c"]
    assert temp["count"] == 5
    assert temp["mean"] == 20.0  # (10+20+30+15+25)/5
    assert temp["min"] == 10.0
    assert temp["max"] == 30.0
    assert temp["median"] == 20.0
    assert temp["missing"] == 0
    assert stats["locations"] == ["North", "South"]


def test_descriptive_stats_on_empty_dataframe_does_not_crash() -> None:
    stats = an.descriptive_stats(clean_df().iloc[0:0])
    assert stats["empty"] is True
    assert stats["record_count"] == 0
    assert stats["date_range"] == {"start": None, "end": None}
    for metric in an.METRICS:
        m = stats["metrics"][metric]
        assert m["count"] == 0
        assert m["mean"] is None and m["max"] is None


def test_stats_exclude_missing_without_zero_fill(tmp_path) -> None:
    """NaN readings must reduce counts, not drag the mean toward 0."""
    df = make_frame(
        [
            ("2025-01-01T08:00:00", "North", 10.0, 100, 40),
            ("2025-01-02T08:00:00", "North", float("nan"), 150, 60),
            ("2025-01-03T08:00:00", "North", 20.0, 200, 80),
        ]
    )
    stats = an.descriptive_stats(df)
    temp = stats["metrics"]["temperature_c"]
    assert temp["count"] == 2
    assert temp["missing"] == 1
    assert temp["mean"] == 15.0  # (10+20)/2, NOT (10+0+20)/3 == 10


# ---------------------------------------------------------------------------
# filtering
# ---------------------------------------------------------------------------
def test_location_filter() -> None:
    filtered, applied = an.filter_dataframe(clean_df(), location="North")
    assert len(filtered) == 3
    assert applied["records_matched"] == 3


def test_unknown_location_raises_with_available_list() -> None:
    with pytest.raises(an.AnalysisError) as exc:
        an.filter_dataframe(clean_df(), location="Nowhere")
    assert "North" in exc.value.message and "South" in exc.value.message


def test_date_range_filters_are_inclusive_of_end_day() -> None:
    df = clean_df()
    filtered, _ = an.filter_dataframe(df, start="2025-01-02", end="2025-01-04")
    dates = set(filtered["timestamp"].dt.date.astype(str))
    assert dates == {"2025-01-02", "2025-01-03", "2025-01-04"}


def test_start_after_end_raises() -> None:
    with pytest.raises(an.AnalysisError):
        an.filter_dataframe(clean_df(), start="2025-02-01", end="2025-01-01")


def test_invalid_date_raises() -> None:
    with pytest.raises(an.AnalysisError) as exc:
        an.filter_dataframe(clean_df(), start="not-a-date")
    assert "ISO" in exc.value.message


def test_filter_result_can_be_empty() -> None:
    filtered, applied = an.filter_dataframe(clean_df(), start="2030-01-01")
    assert len(filtered) == 0
    assert applied["records_matched"] == 0
    # Empty filter results are legal — callers must handle them.
    assert an.descriptive_stats(filtered)["empty"] is True


# ---------------------------------------------------------------------------
# comparisons
# ---------------------------------------------------------------------------
def test_compare_locations_reports_means_and_difference() -> None:
    result = an.compare_locations(clean_df(), "aqi")
    assert result["metric"] == "aqi"
    by_loc = {g["location"]: g["mean"] for g in result["groups"]}
    assert by_loc == {"North": 150.0, "South": 150.0}
    assert result["max_mean_difference"] == 0.0


def test_compare_datasets_math() -> None:
    a = clean_df()
    b = make_frame(
        [
            ("2025-01-01T08:00:00", "X", 0.0, 300, 50),
            ("2025-01-02T08:00:00", "X", 0.0, 300, 50),
        ]
    )
    result = an.compare_datasets(a, "A", "simulated", b, "B", "real", "aqi")
    # A mean = 150, B mean = 300
    assert result["groups"][0]["mean"] == 150.0
    assert result["groups"][1]["mean"] == 300.0
    assert result["difference_a_minus_b"] == -150.0
    assert result["percent_difference"] == -50.0


def test_unknown_metric_raises() -> None:
    with pytest.raises(an.AnalysisError):
        an.validate_metric("noise_level")
    with pytest.raises(an.AnalysisError):
        an.compare_locations(clean_df(), "rainfall")


# ---------------------------------------------------------------------------
# trends
# ---------------------------------------------------------------------------
def _trend_frame(values: list[float]) -> pd.DataFrame:
    stamps = pd.date_range("2025-01-01", periods=len(values), freq="D").strftime(
        "%Y-%m-%dT08:00:00"
    )
    return make_frame(
        [(ts, "North", 20.0, float(v), 50.0) for ts, v in zip(stamps, values)]
    )


def test_trend_rising() -> None:
    values = list(np.linspace(50, 120, 20))  # clear increase
    trend = an.detect_trend(_trend_frame(values), "aqi")
    assert trend["direction"] == "rising"
    assert trend["absolute_change"] > 0
    assert trend["rule"]  # rule text always provided


def test_trend_falling() -> None:
    values = list(np.linspace(120, 50, 20))
    trend = an.detect_trend(_trend_frame(values), "aqi")
    assert trend["direction"] == "falling"


def test_trend_stable_below_threshold() -> None:
    # Wobbles by ±2 AQI around 100 — under the ±10 threshold.
    values = [100, 102, 98, 101, 99, 102, 98, 100, 101, 99,
              100, 102, 98, 101, 99, 100, 101, 99, 100, 100]
    trend = an.detect_trend(_trend_frame(values), "aqi")
    assert trend["direction"] == "stable"


def test_trend_insufficient_data() -> None:
    trend = an.detect_trend(_trend_frame([100, 110, 120]), "aqi")
    assert trend["direction"] == "insufficient_data"


def test_temperature_trend_uses_one_degree_threshold() -> None:
    # +0.5 °C over the period: below the ±1.0 °C threshold -> stable.
    values = np.linspace(20.0, 20.5, 20)
    df = make_frame(
        [
            (ts, "North", float(t), 100, 50)
            for ts, t in zip(
                pd.date_range("2025-01-01", periods=20, freq="D").strftime("%Y-%m-%dT08:00:00"),
                values,
            )
        ]
    )
    assert an.detect_trend(df, "temperature_c")["direction"] == "stable"


# ---------------------------------------------------------------------------
# anomalies
# ---------------------------------------------------------------------------
def test_anomaly_flagged_with_tukey_rule() -> None:
    values = [100.0] * 15 + [400.0]  # clear outlier, 16 readings total
    result = an.detect_anomalies(_trend_frame(values), "aqi")
    assert result["count"] == 1
    assert result["examples"][0]["value"] == 400.0
    assert result["examples"][0]["side"] == "above_upper_fence"
    assert "Tukey" in result["rule"]


def test_anomaly_needs_minimum_readings() -> None:
    result = an.detect_anomalies(_trend_frame([100.0, 400.0]), "aqi")
    assert result["count"] is None
    assert "reason" in result


def test_anomaly_none_in_normal_data() -> None:
    values = [100, 101, 99, 102, 98, 100, 101, 99, 100, 100]
    result = an.detect_anomalies(_trend_frame(values), "aqi")
    assert result["count"] == 0


# ---------------------------------------------------------------------------
# correlation
# ---------------------------------------------------------------------------
def test_correlation_perfect_line_has_r_one_and_caveat() -> None:
    df = make_frame(
        [
            (ts, "North", float(t), float(t * 10), 50.0)
            for ts, t in zip(
                pd.date_range("2025-01-01", periods=12, freq="D").strftime("%Y-%m-%dT08:00:00"),
                range(12),
            )
        ]
    )
    result = an.correlation(df, "temperature_c", "aqi")
    assert result["pearson_r"] == 1.0
    assert "causation" in result["note"]


def test_correlation_insufficient_pairs() -> None:
    result = an.correlation(clean_df(), "temperature_c", "aqi")  # only 5 pairs
    assert result["pearson_r"] is None
    assert "reason" in result


# ---------------------------------------------------------------------------
# insights
# ---------------------------------------------------------------------------
def _loaded_from(df: pd.DataFrame, tmp_path, kind: str = "simulated"):
    root = write_data_root(
        tmp_path / "data",
        {"simulated/x.csv": df.to_csv(index=False)},
        [{"id": "x", "kind": kind, "file": "simulated/x.csv", "name": "X"}],
    )
    return ds.load_dataset("x", root)


def test_insights_include_trends_and_source_tag(tmp_path) -> None:
    values = list(np.linspace(50, 120, 20))
    df = _trend_frame(values)
    loaded = _loaded_from(df, tmp_path)
    insights = an.generate_insights(loaded, loaded.df)

    types = {i["type"] for i in insights}
    assert "trend" in types
    aqi_trend = next(i for i in insights if i["type"] == "trend" and i["metric"] == "aqi")
    assert aqi_trend["data"]["direction"] == "rising"
    assert all(i["source"] == "simulated" for i in insights)
    # Every insight documents the rule it used.
    assert all(i["rule"] for i in insights)


def test_insights_on_empty_filter_result(tmp_path) -> None:
    df = clean_df()
    loaded = _loaded_from(df, tmp_path)
    empty = loaded.df.iloc[0:0]
    insights = an.generate_insights(loaded, empty)
    assert len(insights) == 1
    assert insights[0]["type"] == "data_quality"


def test_insights_flag_anomalies_with_rule(tmp_path) -> None:
    values = [100.0] * 15 + [400.0]
    loaded = _loaded_from(_trend_frame(values), tmp_path)
    insights = an.generate_insights(loaded, loaded.df)
    anomaly = next(i for i in insights if i["type"] == "anomaly")
    assert "Tukey" in anomaly["rule"]
    assert anomaly["data"]["count"] == 1


def test_insights_location_comparison_for_multi_location(tmp_path) -> None:
    loaded = _loaded_from(clean_df(), tmp_path)  # North + South
    insights = an.generate_insights(loaded, loaded.df)
    comparisons = [i for i in insights if i["type"] == "comparison"]
    assert comparisons, "multi-location dataset should produce comparison insights"
    assert all("does not explain a cause" in i["detail"] or "not two measurements" in i["detail"]
               or "no causal" in i["detail"].lower() or "does not" in i["detail"]
               for i in comparisons)
