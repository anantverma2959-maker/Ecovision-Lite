"""End-to-end tests for the Flask API (validation, status codes, JSON shape)."""

from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask

from backend.app import create_app
from backend.tests.conftest import CLEAN_CSV, DIRTY_CSV, write_data_root


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return write_data_root(
        tmp_path / "data",
        {"simulated/clean.csv": CLEAN_CSV, "simulated/dirty.csv": DIRTY_CSV},
        [
            {"id": "clean", "kind": "simulated", "file": "simulated/clean.csv",
             "name": "Clean fixture", "description": "Valid fixture."},
            {"id": "dirty", "kind": "simulated", "file": "simulated/dirty.csv",
             "name": "Dirty fixture", "description": "Known quality problems."},
        ],
    )


@pytest.fixture
def client(data_root: Path) -> Flask.test_client_class:
    app = create_app({"DATA_ROOT": data_root})
    app.config["PROPAGATE_EXCEPTIONS"] = False  # make 500s return JSON
    return app.test_client()


def get_json(client, url: str):
    response = client.get(url)
    payload = response.get_json()
    assert payload is not None, f"{url} must always answer JSON"
    assert response.content_type.startswith("application/json")
    return response, payload


# ---------------------------------------------------------------------------
# /api/health
# ---------------------------------------------------------------------------
def test_health(client) -> None:
    response, payload = get_json(client, "/api/health")
    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["data"]["status"] == "ok"
    assert payload["data"]["registered_datasets"] == 2


# ---------------------------------------------------------------------------
# /api/datasets
# ---------------------------------------------------------------------------
def test_datasets_listing(client) -> None:
    response, payload = get_json(client, "/api/datasets")
    assert response.status_code == 200
    items = payload["data"]["datasets"]
    assert {item["id"] for item in items} == {"clean", "dirty"}
    assert all(item["kind"] == "simulated" for item in items)
    assert all(item["status"] == "ok" for item in items)
    dirty = next(i for i in items if i["id"] == "dirty")
    assert dirty["rows"] == 6  # 9 read - 3 dropped (see conftest)
    assert dirty["data_quality"]["issues"]  # quality problems are visible


# ---------------------------------------------------------------------------
# /api/summary
# ---------------------------------------------------------------------------
def test_summary_happy_path(client) -> None:
    response, payload = get_json(client, "/api/summary?dataset=clean")
    assert response.status_code == 200
    data = payload["data"]
    assert data["dataset"]["id"] == "clean"
    assert data["is_simulated"] is True
    assert data["summary"]["record_count"] == 5
    assert data["summary"]["metrics"]["temperature_c"]["mean"] == 20.0
    assert data["summary"]["metrics"]["temperature_c"]["missing"] == 0
    assert data["data_quality"]["rows_used"] == 5


def test_summary_missing_dataset_param_is_400(client) -> None:
    response, payload = get_json(client, "/api/summary")
    assert response.status_code == 400
    assert payload["success"] is False
    assert "dataset" in payload["error"]["message"]
    assert payload["error"]["code"] == "invalid_request"


def test_summary_unknown_dataset_is_404(client) -> None:
    response, payload = get_json(client, "/api/summary?dataset=nope")
    assert response.status_code == 404
    assert payload["error"]["code"] == "dataset_not_found"


@pytest.mark.parametrize(
    "bad_id",
    [
        "..%2F..%2Fetc%2Fpasswd",          # URL-encoded traversal
        "%2Fetc%2Fpasswd",                 # absolute path
        "..",
    ],
)
def test_path_traversal_ids_are_rejected(client, bad_id: str) -> None:
    response, payload = get_json(client, f"/api/summary?dataset={bad_id}")
    assert response.status_code == 404
    assert payload["error"]["code"] == "dataset_not_found"


def test_summary_bad_date_is_400(client) -> None:
    response, payload = get_json(
        client, "/api/summary?dataset=clean&start=31-12-2024"
    )
    assert response.status_code == 400
    assert "ISO" in payload["error"]["message"]


def test_summary_unknown_location_lists_available(client) -> None:
    response, payload = get_json(
        client, "/api/summary?dataset=clean&location=Atlantis"
    )
    assert response.status_code == 400
    assert "North" in payload["error"]["message"]


def test_summary_filters_work(client) -> None:
    _, payload = get_json(
        client, "/api/summary?dataset=clean&location=North&start=2025-01-01&end=2025-01-02"
    )
    assert payload["data"]["summary"]["record_count"] == 2
    assert payload["data"]["filters"]["records_matched"] == 2


def test_summary_empty_result_returns_200_with_empty_flag(client) -> None:
    response, payload = get_json(client, "/api/summary?dataset=clean&start=2030-01-01")
    assert response.status_code == 200
    assert payload["data"]["summary"]["empty"] is True
    assert payload["data"]["summary"]["record_count"] == 0
    # Missing metrics are null, never zero.
    assert payload["data"]["summary"]["metrics"]["temperature_c"]["mean"] is None


def test_summary_reports_quality_and_never_zero_fills(client) -> None:
    _, payload = get_json(client, "/api/summary?dataset=dirty")
    quality = payload["data"]["data_quality"]
    assert quality["rows_dropped"]["duplicate_record"] == 1
    assert quality["missing_values"]["humidity_pct"] == 1
    assert quality["invalid_values"]["temperature_c"] == 1
    aqi = payload["data"]["summary"]["metrics"]["aqi"]
    # 6 usable rows, but one has a missing AQI -> counted as missing, not 0.
    assert aqi["count"] == 5
    assert aqi["missing"] == 1


# ---------------------------------------------------------------------------
# /api/graphs
# ---------------------------------------------------------------------------
def test_graphs_happy_path(client) -> None:
    response, payload = get_json(client, "/api/graphs?dataset=clean")
    assert response.status_code == 200
    data = payload["data"]
    assert data["chart_type"] == "line"
    assert len(data["labels"]) == 5
    assert len(data["series"]) == 6  # 2 locations x 3 metrics
    for series in data["series"]:
        assert len(series["data"]) == len(data["labels"])
    assert data["empty"] is False


def test_graphs_metric_subset(client) -> None:
    _, payload = get_json(client, "/api/graphs?dataset=clean&metrics=aqi")
    data = payload["data"]
    assert data["metrics"] == ["aqi"]
    assert len(data["series"]) == 2  # 2 locations x 1 metric


def test_graphs_unknown_metric_is_400(client) -> None:
    response, payload = get_json(client, "/api/graphs?dataset=clean&metrics=rainfall")
    assert response.status_code == 400
    assert "rainfall" in payload["error"]["message"]


def test_graphs_compare_adds_second_dataset(client) -> None:
    _, payload = get_json(
        client, "/api/graphs?dataset=clean&metrics=aqi&compare=dirty"
    )
    data = payload["data"]
    assert {s["dataset"] for s in data["series"]} == {"clean", "dirty"}
    assert {d["id"] for d in data["datasets"]} == {"clean", "dirty"}
    # Every series still aligns with the shared labels.
    assert all(len(s["data"]) == len(data["labels"]) for s in data["series"])


def test_graphs_compare_same_dataset_is_400(client) -> None:
    response, payload = get_json(client, "/api/graphs?dataset=clean&compare=clean")
    assert response.status_code == 400
    assert "differ" in payload["error"]["message"]


def test_graphs_missing_values_are_json_null(client) -> None:
    _, payload = get_json(client, "/api/graphs?dataset=dirty&metrics=humidity_pct")
    encoded = payload  # already decoded
    hum_series = [s for s in encoded["data"]["series"] if s["metric"] == "humidity_pct"]
    assert any(None in s["data"] for s in hum_series)
    assert all(0 not in s["data"] or 0.0 not in s["data"] for s in hum_series)


def test_graphs_empty_result_is_200(client) -> None:
    response, payload = get_json(client, "/api/graphs?dataset=clean&start=2030-01-01")
    assert response.status_code == 200
    assert payload["data"]["empty"] is True
    assert payload["data"]["labels"] == []


# ---------------------------------------------------------------------------
# /api/insights
# ---------------------------------------------------------------------------
def test_insights_happy_path(client) -> None:
    response, payload = get_json(client, "/api/insights?dataset=clean")
    assert response.status_code == 200
    data = payload["data"]
    assert data["dataset"]["kind"] == "simulated"
    assert data["is_simulated"] is True
    assert isinstance(data["insights"], list) and data["insights"]
    for insight in data["insights"]:
        assert insight["rule"], "every insight documents the rule it used"
        assert insight["source"] == "simulated"


def test_insights_on_dirty_data_flag_quality(client) -> None:
    _, payload = get_json(client, "/api/insights?dataset=dirty")
    types = [i["type"] for i in payload["data"]["insights"]]
    assert "data_quality" in types


def test_insights_compare_real_scenario(client) -> None:
    _, payload = get_json(
        client, "/api/insights?dataset=clean&compare=dirty&metric=aqi"
    )
    comparisons = [
        i for i in payload["data"]["insights"] if i["type"] == "comparison"
    ]
    assert comparisons
    compared = next(
        i for i in comparisons if "vs" in i["title"] and i["data"].get("groups")
    )
    assert compared["data"]["groups"][0]["source"] == "simulated"


def test_insights_bad_metric_is_400(client) -> None:
    response, payload = get_json(
        client, "/api/insights?dataset=clean&compare=dirty&metric=rainfall"
    )
    assert response.status_code == 400


def test_insights_empty_result_still_explains(client) -> None:
    response, payload = get_json(client, "/api/insights?dataset=clean&start=2030-01-01")
    assert response.status_code == 200
    insights = payload["data"]["insights"]
    assert len(insights) == 1
    assert insights[0]["type"] == "data_quality"


# ---------------------------------------------------------------------------
# Protocol-level behaviour
# ---------------------------------------------------------------------------
def test_unknown_route_returns_json_404(client) -> None:
    response, payload = get_json(client, "/api/does-not-exist")
    assert response.status_code == 404
    assert payload["error"]["code"] == "not_found"


def test_post_is_json_405(client) -> None:
    post = client.post("/api/health")
    payload = post.get_json()
    assert post.status_code == 405
    assert payload["error"]["code"] == "method_not_allowed"


def test_cors_headers_present_for_frontend(client) -> None:
    response = client.get("/api/health")
    assert response.headers["Access-Control-Allow-Origin"] == "*"


def test_missing_data_root_returns_json_500(tmp_path: Path) -> None:
    app = create_app({"DATA_ROOT": tmp_path / "does-not-exist"})
    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()
    response = client.get("/api/datasets")
    payload = response.get_json()
    assert response.status_code == 500
    assert payload["success"] is False
    assert payload["error"]["code"] == "dataset_config_error"
    assert "Traceback" not in response.get_data(as_text=True)


def test_shipped_registry_works_end_to_end() -> None:
    """The project's real data root must serve every endpoint successfully."""
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()

    _, listing = get_json(client, "/api/datasets")
    ids = [item["id"] for item in listing["data"]["datasets"]]
    assert ids, "shipped registry must expose datasets"
    first = ids[0]

    for endpoint in ("summary", "graphs", "insights"):
        response, payload = get_json(client, f"/api/{endpoint}?dataset={first}")
        assert response.status_code == 200, f"{endpoint} failed: {payload}"
        assert payload["success"] is True
