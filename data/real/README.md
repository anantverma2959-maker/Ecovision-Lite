# Real environmental datasets (Person 3)

Files in this folder must follow the agreed schema:

```text
timestamp,location,temperature_c,aqi,humidity_pct
```

- `timestamp` — ISO 8601, e.g. `2025-01-01T08:00:00`
- `location` — free-text place name
- `temperature_c` — degrees Celsius
- `aqi` — Air Quality Index (0–500)
- `humidity_pct` — relative humidity percentage (0–100)

After adding a CSV here, register it in `data/datasets.json` with
`"kind": "real"` and a relative path such as `real/my_station.csv`.
Only registered dataset IDs are reachable through the API.

This folder is intentionally empty until real data is supplied.
Never place fictional readings here or label them as real.
