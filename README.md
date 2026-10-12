# EcoVision Lite

Environmental Intelligence Platform — Class 12 CBSE Informatics Practices
project. Processes environmental readings (CSV), returns statistics,
chart-ready data and explainable insights through a JSON API, and offers
optional Manim animations for explanatory visuals.

**This repository currently contains the backend (Person 2), data folder
(Person 3) and API contract. The frontend lives in `frontend/` (Person 1).**

## Quick start

```bash
# 1. create the virtual environment (once)
python3 -m venv .venv

# 2. install dependencies (once)
.venv/bin/pip install -r requirements.txt

# 3. run the API from the project root
.venv/bin/python -m backend.app
# → http://127.0.0.1:5000

# 4. run the tests
.venv/bin/python -m pytest backend/tests -q
```

Optional environment variables: `ECOVISION_HOST`, `ECOVISION_PORT`,
`ECOVISION_DEBUG=1`.

## Endpoints

| Endpoint | Purpose |
|----------|---------|
| `GET /api/health` | Is the backend running? |
| `GET /api/datasets` | List registered datasets (real/simulated) |
| `GET /api/summary?dataset=<id>` | Descriptive statistics + data quality |
| `GET /api/graphs?dataset=<id>` | Chart-ready time series (+ `compare`, `metrics`, date/location filters) |
| `GET /api/insights?dataset=<id>` | Explainable trends, anomalies, comparisons |

Full request/response shapes, error codes and analysis thresholds:
**[docs/API_CONTRACT.md](docs/API_CONTRACT.md)**.

```bash
curl "http://127.0.0.1:5000/api/summary?dataset=sim_city_2025"
curl "http://127.0.0.1:5000/api/graphs?dataset=sim_city_2025&metrics=aqi"
curl "http://127.0.0.1:5000/api/insights?dataset=sim_city_2025&compare=sim_lakeside_2025"
```

## Project structure

```text
EcoVision-Lite/
├── frontend/                 # Person 1 — UI (not touched by backend)
├── backend/
│   ├── app.py                # Flask app: routes, validation, JSON errors
│   ├── datasets.py           # registry, safe loading, validation, quality
│   ├── analysis.py           # stats, filters, comparisons, insights
│   ├── visualizations.py     # chart-ready JSON payloads
│   ├── manim_scenes.py       # optional Manim animations
│   ├── tools/                # simulated-data generator, render tool
│   └── tests/                # pytest suite (84 tests)
├── data/
│   ├── real/                 # Person 3 — real CSVs go here
│   ├── simulated/            # fictional generated CSVs (clearly marked)
│   └── datasets.json         # the only way datasets are registered
├── docs/
│   ├── API_CONTRACT.md       # agreement between backend and frontend
│   └── TEAM_WORKFLOW.md
├── requirements.txt
└── README.md
```

## Data

Schema (agreed): `timestamp,location,temperature_c,aqi,humidity_pct`

- Timestamps ISO 8601 (`2025-01-01T08:00:00`).
- Datasets are **only** reachable by registering them in
  `data/datasets.json` — the API never accepts file paths from clients.
- `kind` is `real` or `simulated`; simulated data is fictional and is
  labelled as such in every API response.
- Missing/invalid values are reported, **never replaced with 0**.
- Regenerate the sample fictional data (deterministic):
  `.venv/bin/python -m backend.tools.generate_simulated_data`

## Optional: Manim animations

```bash
.venv/bin/pip install manim          # needs ffmpeg + cairo/pango (system)
.venv/bin/python -m backend.tools.render_animations
# → media/videos/**/*.mp4
```

The API and the test suite work without Manim.

## Tests

```bash
.venv/bin/python -m pytest backend/tests -q
```

Covers: dataset validation & path-safety, cleaning/quality counts,
statistics, filters, comparisons, trend/anomaly rules, chart payloads,
and every API endpoint (status codes + JSON shape).

## Honesty rules baked into the code

- No missing value is ever silently converted to zero.
- Every insight documents the rule/threshold that produced it.
- Correlation is reported as association, never as causation.
- Simulated readings are tagged `simulated` in every response.
- No paid APIs, no hardcoded credentials, modest hardware requirements.
