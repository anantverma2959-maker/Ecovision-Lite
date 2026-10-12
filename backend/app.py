"""Flask application for EcoVision Lite — JSON API only.

Run from the project root:

    python -m backend.app          # http://127.0.0.1:5000

Endpoints (see docs/API_CONTRACT.md):

    GET /api/health
    GET /api/datasets
    GET /api/summary?dataset=<id>[&location=][&start=][&end=]
    GET /api/graphs?dataset=<id>[&metrics=aqi,temperature_c][&location=][&start=][&end=][&compare=<id>]
    GET /api/insights?dataset=<id>[&location=][&start=][&end=][&compare=<id>]

Rules enforced here:

* dataset IDs come only from data/datasets.json — clients cannot pass paths;
* every response is JSON, including all error responses;
* 400 = bad input, 404 = unknown dataset/route, 500 = broken server-side data.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

# Allow `python backend/app.py` as well as `python -m backend.app`.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask, Response, jsonify, request

from backend import analysis, datasets, visualizations

APP_VERSION = "1.0.0"


def _error_payload(code: str, message: str) -> dict[str, Any]:
    return {"success": False, "error": {"code": code, "message": message}}


def _ok(data: dict[str, Any]) -> Response:
    return jsonify({"success": True, "data": data})


def _required_param(name: str) -> str:
    value = request.args.get(name, "").strip()
    if not value:
        raise analysis.AnalysisError(
            f"Missing required query parameter '{name}'. "
            f"Example: ?{name}=<dataset_id>"
        )
    return value


def _parse_metrics(raw: str | None) -> list[str]:
    if not raw:
        return list(analysis.METRICS)
    metrics = [part.strip() for part in raw.split(",") if part.strip()]
    return analysis.validate_metrics(metrics)


def _filter_args() -> dict[str, Any]:
    return {
        "location": request.args.get("location") or None,
        "start": request.args.get("start") or None,
        "end": request.args.get("end") or None,
    }


def _load_and_filter(dataset_id: str, data_root: Path | None):
    """Load one dataset and apply the shared location/date filters."""
    loaded = datasets.load_dataset(dataset_id, data_root)
    filters = _filter_args()
    filtered, applied = analysis.filter_dataframe(loaded.df, **filters)
    return loaded, filtered, applied


def create_app(config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    app.config["DATA_ROOT"] = (config or {}).get("DATA_ROOT")

    def data_root() -> Path | None:
        return app.config.get("DATA_ROOT")

    # -- CORS: let a separately-served frontend (Person 1) call the API ------
    @app.after_request
    def add_cors_headers(response: Response) -> Response:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    # -- Health ---------------------------------------------------------------
    @app.get("/api/health")
    def health():
        root = data_root() or datasets.default_data_root()
        registry_ok = (root / "datasets.json").is_file()
        return _ok(
            {
                "status": "ok" if registry_ok else "degraded",
                "version": APP_VERSION,
                "dataset_registry": "present" if registry_ok else "missing",
                "registered_datasets": len(datasets.load_registry(root))
                if registry_ok
                else 0,
            }
        )

    # -- Dataset listing ------------------------------------------------------
    @app.get("/api/datasets")
    def list_datasets():
        listing = datasets.list_datasets(data_root())
        return _ok({"datasets": listing, "count": len(listing)})

    # -- Descriptive statistics ----------------------------------------------
    @app.get("/api/summary")
    def summary():
        dataset_id = _required_param("dataset")
        loaded, filtered, applied = _load_and_filter(dataset_id, data_root())
        return _ok(
            {
                "dataset": {
                    "id": loaded.id,
                    "name": loaded.name,
                    "kind": loaded.kind,
                    "description": loaded.description,
                },
                "filters": applied,
                "summary": analysis.descriptive_stats(filtered),
                "data_quality": loaded.quality,
                "is_simulated": loaded.kind == "simulated",
            }
        )

    # -- Chart-ready graph data ------------------------------------------------
    @app.get("/api/graphs")
    def graphs():
        dataset_id = _required_param("dataset")
        metrics = _parse_metrics(request.args.get("metrics"))
        loaded, filtered, applied = _load_and_filter(dataset_id, data_root())

        compared: list[tuple[datasets.LoadedDataset, Any]] = []
        compare_id = request.args.get("compare") or None
        if compare_id:
            if compare_id == dataset_id:
                raise analysis.AnalysisError("'compare' must differ from 'dataset'.")
            other = datasets.load_dataset(compare_id, data_root())
            other_filtered, _ = analysis.filter_dataframe(
                other.df,
                location=applied["location"]
                if applied["location"] in set(other.df["location"])
                else None,
                start=applied["start"],
                end=applied["end"],
            )
            compared.append((other, other_filtered))

        payload = visualizations.build_line_payload(
            loaded,
            filtered,
            metrics,
            filters=applied,
            compared=compared,
        )
        return _ok(payload)

    # -- Insights --------------------------------------------------------------
    @app.get("/api/insights")
    def insights():
        dataset_id = _required_param("dataset")
        loaded, filtered, applied = _load_and_filter(dataset_id, data_root())

        comparison = None
        compare_id = request.args.get("compare") or None
        if compare_id:
            if compare_id == dataset_id:
                raise analysis.AnalysisError("'compare' must differ from 'dataset'.")
            other = datasets.load_dataset(compare_id, data_root())
            other_filtered, _ = analysis.filter_dataframe(
                other.df,
                location=applied["location"]
                if applied["location"] in set(other.df["location"])
                else None,
                start=applied["start"],
                end=applied["end"],
            )
            comparison = analysis.compare_datasets(
                filtered,
                loaded.name,
                loaded.kind,
                other_filtered,
                other.name,
                other.kind,
                request.args.get("metric", "aqi"),
            )

        return _ok(
            {
                "dataset": {"id": loaded.id, "name": loaded.name, "kind": loaded.kind},
                "filters": applied,
                "insights": analysis.generate_insights(
                    loaded, filtered, compare=comparison
                ),
                "is_simulated": loaded.kind == "simulated",
            }
        )

    # -- Errors: everything, always JSON ---------------------------------------
    @app.errorhandler(datasets.DatasetError)
    def handle_dataset_error(exc: datasets.DatasetError):
        return _error_payload(exc.code, exc.message), exc.status_code

    @app.errorhandler(analysis.AnalysisError)
    def handle_analysis_error(exc: analysis.AnalysisError):
        return _error_payload(exc.code, exc.message), exc.status_code

    @app.errorhandler(404)
    def handle_not_found(_exc):
        return (
            _error_payload(
                "not_found",
                "Route not found. See docs/API_CONTRACT.md for the API surface.",
            ),
            404,
        )

    @app.errorhandler(405)
    def handle_method_not_allowed(_exc):
        return (
            _error_payload("method_not_allowed", "Only GET is supported."),
            405,
        )

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        # Never leak a stack trace to the client; log it server-side.
        app.logger.exception("Unhandled error while serving %s", request.path)
        return (
            _error_payload("internal_error", "Unexpected server error."),
            500,
        )

    return app


app = create_app()


if __name__ == "__main__":
    host = os.environ.get("ECOVISION_HOST", "127.0.0.1")
    port = int(os.environ.get("ECOVISION_PORT", "5000"))
    debug = os.environ.get("ECOVISION_DEBUG", "").lower() in {"1", "true", "yes"}
    print(f"EcoVision Lite API on http://{host}:{port} (debug={debug})")
    app.run(host=host, port=port, debug=debug)
