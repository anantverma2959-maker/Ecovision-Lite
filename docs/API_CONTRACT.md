# EcoVision Lite — API Contract

**Version:** 1.0.0 · **Owner:** Backend developer (Person 2) · **Consumers:** Frontend (Person 1)

> **Change policy:** endpoint names and response shapes in this file are
> agreed between team members. Propose a change in the team chat *first*,
> explain why it is necessary, and only then edit this file and the code.
> Every change must be logged in the Changelog at the bottom.

---

## 1. Conventions

- Base URL (development): `http://127.0.0.1:5000`
- Every response is `Content-Type: application/json`.
- **Every** response — success or error — uses this envelope:

```json
{ "success": true,  "data": { } }
```
```json
{ "success": false, "error": { "code": "invalid_request", "message": "…" } }
```

- All dates are **ISO 8601**: `2025-01-31` or `2025-01-31T08:00:00`.
  Loose formats such as `31-12-2024` are rejected with HTTP 400.
- CORS is open (`Access-Control-Allow-Origin: *`) so a separately served
  frontend can call the API during development.

### Status codes

| Code | Meaning | Example |
|------|---------|---------|
| 200 | OK (including legitimately empty results) | normal requests |
| 400 | Bad input from the client | missing `dataset`, bad date, unknown metric/location |
| 404 | Unknown dataset ID or unknown route | `dataset=../../etc/passwd` |
| 405 | Wrong HTTP method (only GET is supported) | `POST /api/health` |
| 500 | Server-side data problem (broken registry/CSV) | registered file missing |

### Dataset IDs (security rule)

Clients send **dataset IDs, never filesystem paths**. IDs must match
`[A-Za-z0-9][A-Za-z0-9_-]*` and exist in `data/datasets.json`. Anything with
`/`, `..`, or a leading absolute path simply matches no registered ID → 404.
The server additionally refuses registry entries that resolve outside
`data/`.

---

## 2. Endpoints

### `GET /api/health`

```json
{ "success": true, "data": {
    "status": "ok", "version": "1.0.0",
    "dataset_registry": "present", "registered_datasets": 2 } }
```

### `GET /api/datasets`

Lists every registered dataset. A broken file does not break the list — that
entry appears with `"status": "unavailable"` and an explanation.

```json
{ "success": true, "data": { "count": 2, "datasets": [
  { "id": "sim_city_2025", "name": "…", "kind": "simulated",
    "description": "…", "status": "ok", "rows": 362,
    "locations": ["North District", "South District"],
    "date_range": { "start": "2025-01-01T08:00:00", "end": "2025-06-30T08:00:00" },
    "columns": ["timestamp","location","temperature_c","aqi","humidity_pct"],
    "data_quality": { "rows_read": 362, "rows_dropped": { "…": 0 },
                      "missing_values": 3, "issues": ["…"] } }
] } }
```

- **`kind`** is `"real"` or `"simulated"` — the frontend must badge
  simulated data visibly.

### `GET /api/summary?dataset=<id>[&location=][&start=][&end=]`

Descriptive statistics.

| Parameter | Required | Notes |
|-----------|----------|-------|
| `dataset` | yes | registered ID |
| `location` | no | must exist in the dataset, else 400 (message lists available) |
| `start`, `end` | no | ISO dates; `end` as plain date includes that whole day |

```json
{ "success": true, "data": {
  "dataset": { "id": "sim_city_2025", "name": "…", "kind": "simulated", "description": "…" },
  "filters": { "location": "North District", "start": null, "end": null, "records_matched": 181 },
  "summary": {
    "empty": false, "record_count": 181,
    "date_range": { "start": "…", "end": "…" },
    "locations": ["North District"],
    "metrics": {
      "temperature_c": { "count": 181, "missing": 0, "mean": 24.5,
                         "min": 17.1, "max": 33.2, "median": 24.6,
                         "std": 3.9, "p25": 21.8, "p75": 27.4 },
      "aqi": { "…": "…" }, "humidity_pct": { "…": "…" } },
    "note": "Statistics use valid readings only; … never replaced with 0." },
  "data_quality": { "rows_read": 362, "rows_used": 362,
                    "rows_dropped": { "unparseable_timestamp": 0,
                                      "missing_location": 0, "duplicate_record": 0 },
                    "missing_values": { "temperature_c": 0, "aqi": 0, "humidity_pct": 3 },
                    "invalid_values": { "…": 0 }, "out_of_range_values": { "…": 0 },
                    "date_range": { "…": "…" }, "locations": ["…"],
                    "issues": ["humidity_pct: 3 missing value(s) — left blank, never replaced with 0."] },
  "is_simulated": true } }
```

An **empty filter result is still 200** with `"empty": true`, `count: 0`,
and `null` statistics — never zeros.

### `GET /api/graphs?dataset=<id>[&metrics=][&location=][&start=][&end=][&compare=<id>]`

Chart-ready data for the dashboard.

| Parameter | Required | Notes |
|-----------|----------|-------|
| `dataset` | yes | primary dataset |
| `metrics` | no | comma list, default `temperature_c,aqi,humidity_pct` |
| `compare` | no | second dataset ID (≠ `dataset`) to overlay |
| `location`, `start`, `end` | no | as above; location applies to datasets that contain it |

```json
{ "success": true, "data": {
  "chart_type": "line",
  "labels": ["2025-01-01T08:00:00", "2025-01-02T08:00:00"],
  "series": [
    { "key": "sim_city_2025|North District|aqi",
      "dataset": "sim_city_2025", "source": "simulated",
      "location": "North District", "metric": "aqi",
      "metric_label": "Air Quality Index (AQI)", "unit": "AQI",
      "color": "#4b3f72", "label": "Air Quality Index (AQI) · North District · …",
      "data": [91.0, 89.0] } ],
  "summary_means": [
    { "dataset": "sim_city_2025", "source": "simulated",
      "location": "North District", "metric": "aqi", "mean": 94.2,
      "count": 181, "min": 41.0, "max": 178.0 } ],
  "datasets": [ { "id": "…", "name": "…", "kind": "simulated" } ],
  "metrics": ["aqi"], "filters": { "…": "…" },
  "empty": false,
  "notes": ["null marks a missing measurement; …"] } }
```

Rendering rules for the frontend:

- `labels[i]` is the x value for `series[*].data[i]` (same length always).
- `null` in `data` = missing measurement → draw a **gap**. Never draw 0.
- `summary_means` is ready for bar charts comparing locations/datasets.

### `GET /api/insights?dataset=<id>[&location=][&start=][&end=][&compare=<id>][&metric=]`

Explainable, rule-based observations. **Every insight carries `rule` (the
threshold/rule used) and `source` (`real`/`simulated`).**

```json
{ "success": true, "data": {
  "dataset": { "id": "…", "name": "…", "kind": "simulated" },
  "filters": { "…": "…" },
  "insights": [
    { "type": "trend", "metric": "aqi",
      "title": "Air Quality Index (AQI) is rising",
      "detail": "…", "data": { "direction": "rising", "first_segment_mean": 88.1, "…": "…" },
      "rule": "Mean of the last 20% of readings is compared with the mean of the first 20% (at least 5 readings each). …",
      "source": "simulated" } ],
  "is_simulated": true } }
```

Insight `type` values: `trend`, `anomaly`, `comparison`, `correlation`,
`data_quality`.

---

## 3. Data rules (schema & cleaning)

CSV schema: `timestamp,location,temperature_c,aqi,humidity_pct`

1. Required columns must exist; otherwise the dataset is rejected (500).
2. Timestamps must parse as ISO 8601; unparseable rows are **skipped and counted**.
3. Numeric cells that cannot be parsed become **missing (null)** and are counted.
   **Missing values are never replaced with 0.**
4. Values outside plausible ranges are treated as invalid (reported, then missing):
   temperature −40…55 °C, AQI 0…500, humidity 0…100 %.
5. Duplicate `(timestamp, location)` records are counted; the first is kept.
6. Everything found is listed in `data_quality.issues`.

## 4. Analysis rules (thresholds used)

| Analysis | Rule | Threshold |
|----------|------|-----------|
| **Trend** | mean of last 20% of readings vs mean of first 20% (≥5 readings each) | rising/falling needs AQI ±10, temperature ±1.0 °C, humidity ±5 points; smaller = stable |
| **Anomaly** | Tukey fences: `< Q1 − 1.5·IQR` or `> Q3 + 1.5·IQR` | needs ≥8 valid readings; absolute sanity bounds applied at cleaning |
| **Correlation** | Pearson r on complete pairs | needs ≥10 pairs; reported as **association only — correlation does not prove causation** |
| **Location / dataset comparison** | difference of averages over the selected period | descriptive only, no causal claim |

Empty results return an explicit `data_quality` insight instead of silence.

## 5. Simulated vs real

- Datasets are registered with `"kind": "real"` or `"kind": "simulated"`.
- Every endpoint exposes this (`kind`, `source`, `is_simulated`).
- Fictional readings must never be registered as `real` (see data/real/README.md).

## 6. Manim animations (optional)

Manim is **not** required by the API. To render the explanatory animations:

```bash
pip install manim            # plus system ffmpeg/cairo/pango
python -m backend.tools.render_animations          # both scenes, 720p
manim -qm backend/manim_scenes.py AqiTrendScene    # or directly
```

Output: `media/videos/…/*.mp4`. Scenes read the same registry as the API and
print a SIMULATED badge when the dataset is fictional.

## Changelog

| Date | Change | Proposed by |
|------|--------|-------------|
| 2026-10-12 | Initial contract v1.0.0 with the five agreed endpoints (fresh scaffold; no prior contract existed on disk). | Person 2 |
