# Weather Forecast Tracker

A Dockerized Python service that tracks how NWS (weather.gov) hourly temperature forecasts change over time for configured locations. Each polling cycle stores a complete snapshot of the next 72 hours of forecast data.

## How it works

```
APScheduler (every N min) → weather.gov API → SQLite DB ← FastAPI REST API
```

| Module | Role |
|--------|------|
| `app/services/weather_client.py` | Async NWS API client with retry/backoff |
| `app/services/forecast_service.py` | Fetch-and-persist + query business logic |
| `app/services/scheduler.py` | Background polling job |
| `app/api/routes.py` | REST endpoints |
| `app/models.py` | SQLAlchemy ORM — Location → Snapshot → HourlyForecast |
| `app/config.py` | Pydantic-Settings configuration |

## Prerequisites

- Docker ≥ 24 + Docker Compose ≥ 2 (for containerised run)
- Python ≥ 3.9 (for local run)

> **No API key required.** weather.gov is a free public API. Only US coordinates are supported (CONUS, Alaska, Hawaii, US territories).

## Quick Start (Docker)

**1. Set your location** — edit `config/locations.json`:

```json
{ "location": { "lat": "39.7456", "lon": "-97.0892" } }
```

Multiple locations are also supported:

```json
{ "locations": [{ "lat": "39.7456", "lon": "-97.0892" }, { "lat": "40.7128", "lon": "-74.0060" }] }
```

**2. Build and run:**

```bash
docker compose up -d
```

**3. Verify:**

```bash
curl http://localhost:8000/api/v1/health
```

**4. Stop:**

```bash
docker compose down
```

The SQLite database persists in `./data/` across restarts.

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m uvicorn app.main:app --reload
```

**Run tests:**

```bash
pytest
```

## Configuration

Copy `.env.example` to `.env` to override defaults:

| Variable | Default | Description |
|----------|---------|-------------|
| `POLL_INTERVAL_MINUTES` | `60` | How often to poll NWS (minutes) |
| `DATABASE_URL` | `sqlite+aiosqlite:///data/forecasts.db` | SQLAlchemy connection string |
| `LOCATIONS_CONFIG_FILE` | `config/locations.json` | Path to locations file |
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8000` | Listen port |

## API Reference

Swagger UI: `http://localhost:8000/docs`

### `GET /api/v1/health`
```json
{ "status": "ok", "locations_tracked": 1, "total_snapshots": 12 }
```

### `GET /api/v1/locations`
```json
{ "locations": [{ "lat": 39.7456, "lon": -97.0892 }], "poll_interval_minutes": 60 }
```

### `GET /api/v1/forecasts/range`

Returns the highest and lowest temperature ever recorded across all snapshots for a given location, date, and UTC hour.

| Parameter | Type | Description |
|-----------|------|-------------|
| `lat` | float | Latitude (−90 to 90) |
| `lon` | float | Longitude (−180 to 180) |
| `date` | string | `YYYY-MM-DD` (UTC) |
| `hour` | integer | UTC hour 0–23 |

```bash
curl "http://localhost:8000/api/v1/forecasts/range?lat=39.7456&lon=-97.0892&date=2026-06-05&hour=18"
```

```json
{
  "lat": 39.7456,
  "lon": -97.0892,
  "forecast_date": "2026-06-05",
  "hour": 18,
  "highest_temperature": 88.0,
  "lowest_temperature": 82.0,
  "temperature_unit": "F",
  "observation_count": 6
}
```

`observation_count` — number of distinct snapshots that contained a forecast for this slot. The spread between high and low grows with each poll cycle.

## Database Schema

```
locations         — id, lat, lon, grid_wfo, grid_x, grid_y, forecast_hourly_url
forecast_snapshots — id, location_id, retrieved_at (UTC)
hourly_forecasts  — id, snapshot_id, forecast_time_utc, temperature, temperature_unit
```

All timestamps stored as naive UTC.

## Assumptions

1. **NWS coverage only** — US territories only; non-US coordinates are skipped with a warning.
2. **Fahrenheit** — NWS returns °F for US locations; no unit conversion is performed.
3. **UTC storage** — NWS local times are converted to UTC before storage; callers handle local-time conversion.
4. **4 decimal place precision** — lat/lon matched by exact float equality; use the same precision in queries as in `locations.json`.
5. **Single process** — SQLite is appropriate here; swap `DATABASE_URL` to PostgreSQL for multi-process deployments.
6. **72-hour window** — forecast periods beyond 72 hours from retrieval time are discarded.
7. **No eviction policy** — the database grows indefinitely; prune old `forecast_snapshots` rows manually for long-running deployments.