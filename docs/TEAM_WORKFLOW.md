# EcoVision Lite — Team Workflow

## Roles

| Person | Owns | May edit |
|--------|------|----------|
| Person 1 | Frontend, UI design | `frontend/` |
| Person 2 | Python backend, analysis, graphs, integration | `backend/`, `docs/API_CONTRACT.md`, `requirements.txt`, `README.md` |
| Person 3 | Datasets, simulated readings, validation | `data/` (except `datasets.json` — propose entries, see below) |

Do not edit files owned by others. Need a change there? Ask first.

## Changing the API (contract-first)

1. **Propose** the change to the team: what endpoint/field changes and why
   it is genuinely necessary.
2. **Agree** on the new shape (Person 1 must be able to consume it).
3. Person 2 **updates `docs/API_CONTRACT.md` first**, adding a row to its
   Changelog, then changes the code.
4. Add/adjust a test that pins the new behaviour.

Never change a response shape silently — the frontend will break.

## Data workflow (Person 3)

1. Produce a CSV with the agreed schema:
   `timestamp,location,temperature_c,aqi,humidity_pct`
2. Real measurements → `data/real/`; fictional/simulated → `data/simulated/`.
   Never store fictional readings as `kind: "real"`.
3. Register it in `data/datasets.json`:

```json
{ "id": "my_station_2025", "kind": "real",
  "file": "real/my_station_2025.csv",
  "name": "My Station 2025", "description": "…" }
```

4. IDs must match `[A-Za-z0-9][A-Za-z0-9_-]*` (no paths, no dots).
5. Check quality via `GET /api/datasets` — `data_quality.issues` lists
   duplicates, missing values and invalid readings automatically.

## Frontend integration (Person 1)

- Read `docs/API_CONTRACT.md`; call only the documented endpoints.
- Treat `null` in `graphs` series data as a gap (never render 0).
- Badge any dataset/series with `source`/`kind` = `simulated`.
- Development server sends permissive CORS, so
  `fetch("http://127.0.0.1:5000/api/…")` works from any local port.

## Running things

```bash
.venv/bin/python -m backend.app          # API on :5000
.venv/bin/python -m pytest backend/tests -q
.venv/bin/python -m backend.tools.generate_simulated_data   # regenerate sample data
.venv/bin/python -m backend.tools.render_animations         # optional Manim renders
```

All commands run from the project root.

## Ground rules

- Small, documented, incremental changes; tests must pass before commit.
- No paid APIs, no external services, no hardcoded credentials.
- Never present simulated data as real measurements.
- Explain what changed and why — it must be defensible in the viva.
