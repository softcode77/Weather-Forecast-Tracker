"""
Integration tests for the API layer.

Tests operate against an in-memory SQLite database and a patched scheduler,
so no real NWS API calls are made. See conftest.py for fixture setup.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ForecastSnapshot, HourlyForecast, Location


# ── /health ───────────────────────────────────────────────────────────────────

async def test_health_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["locations_tracked"] == 0
    assert body["total_snapshots"] == 0


async def test_health_reflects_db_state(client: AsyncClient, db_session: AsyncSession) -> None:
    loc = Location(lat=39.7456, lon=-97.0892)
    db_session.add(loc)
    await db_session.flush()
    snap = ForecastSnapshot(location_id=loc.id, retrieved_at=datetime(2024, 6, 1, 12, 0, 0))
    db_session.add(snap)
    await db_session.commit()

    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["locations_tracked"] == 1
    assert body["total_snapshots"] == 1


# ── /locations ────────────────────────────────────────────────────────────────

async def test_list_locations_returns_config(client: AsyncClient) -> None:
    response = await client.get("/api/v1/locations")
    assert response.status_code == 200
    body = response.json()
    assert "locations" in body
    assert "poll_interval_minutes" in body
    assert isinstance(body["locations"], list)


# ── /forecasts/range ──────────────────────────────────────────────────────────

async def test_forecast_range_returns_404_when_no_data(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/forecasts/range",
        params={"lat": 39.7456, "lon": -97.0892, "date": "2024-06-01", "hour": 14},
    )
    assert response.status_code == 404


async def test_forecast_range_returns_min_max(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Min and max should span across multiple snapshots for the same slot."""
    loc = Location(lat=39.7456, lon=-97.0892)
    db_session.add(loc)
    await db_session.flush()

    snap1 = ForecastSnapshot(location_id=loc.id, retrieved_at=datetime(2024, 6, 1, 0, 0, 0))
    snap2 = ForecastSnapshot(location_id=loc.id, retrieved_at=datetime(2024, 6, 1, 6, 0, 0))
    db_session.add_all([snap1, snap2])
    await db_session.flush()

    target_time = datetime(2024, 6, 2, 14, 0, 0)  # Jun 2 at 14:00 UTC
    db_session.add_all(
        [
            HourlyForecast(
                snapshot_id=snap1.id,
                forecast_time_utc=target_time,
                temperature=72.0,
                temperature_unit="F",
            ),
            HourlyForecast(
                snapshot_id=snap2.id,
                forecast_time_utc=target_time,
                temperature=68.0,
                temperature_unit="F",
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/forecasts/range",
        params={"lat": 39.7456, "lon": -97.0892, "date": "2024-06-02", "hour": 14},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["highest_temperature"] == 72.0
    assert body["lowest_temperature"] == 68.0
    assert body["temperature_unit"] == "F"
    assert body["observation_count"] == 2
    assert body["forecast_date"] == "2024-06-02"


async def test_forecast_range_excludes_different_hour(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Records at a different hour must not affect the result."""
    loc = Location(lat=39.7456, lon=-97.0892)
    db_session.add(loc)
    await db_session.flush()

    snap = ForecastSnapshot(location_id=loc.id, retrieved_at=datetime(2024, 6, 1, 0, 0, 0))
    db_session.add(snap)
    await db_session.flush()

    db_session.add_all(
        [
            HourlyForecast(
                snapshot_id=snap.id,
                forecast_time_utc=datetime(2024, 6, 2, 14, 0, 0),
                temperature=70.0,
                temperature_unit="F",
            ),
            # Different hour — should NOT be included
            HourlyForecast(
                snapshot_id=snap.id,
                forecast_time_utc=datetime(2024, 6, 2, 15, 0, 0),
                temperature=999.0,
                temperature_unit="F",
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/forecasts/range",
        params={"lat": 39.7456, "lon": -97.0892, "date": "2024-06-02", "hour": 14},
    )
    assert response.status_code == 200
    assert response.json()["highest_temperature"] == 70.0


async def test_forecast_range_excludes_different_location(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Records for a different location must not bleed into an unrelated query."""
    loc_a = Location(lat=39.7456, lon=-97.0892)
    loc_b = Location(lat=40.0000, lon=-75.0000)
    db_session.add_all([loc_a, loc_b])
    await db_session.flush()

    snap_a = ForecastSnapshot(location_id=loc_a.id, retrieved_at=datetime(2024, 6, 1, 0))
    snap_b = ForecastSnapshot(location_id=loc_b.id, retrieved_at=datetime(2024, 6, 1, 0))
    db_session.add_all([snap_a, snap_b])
    await db_session.flush()

    target = datetime(2024, 6, 2, 10, 0, 0)
    db_session.add_all(
        [
            HourlyForecast(snapshot_id=snap_a.id, forecast_time_utc=target, temperature=55.0, temperature_unit="F"),
            HourlyForecast(snapshot_id=snap_b.id, forecast_time_utc=target, temperature=999.0, temperature_unit="F"),
        ]
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/forecasts/range",
        params={"lat": 39.7456, "lon": -97.0892, "date": "2024-06-02", "hour": 10},
    )
    assert response.status_code == 200
    assert response.json()["highest_temperature"] == 55.0


# ── Input validation ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "params",
    [
        {"lat": 39.7456, "lon": -97.0892, "date": "2024-06-01", "hour": 25},   # hour out of range
        {"lat": 39.7456, "lon": -97.0892, "date": "2024-06-01", "hour": -1},   # hour negative
        {"lat": 91.0,    "lon": -97.0892, "date": "2024-06-01", "hour": 12},   # lat out of range
        {"lat": 39.7456, "lon": -181.0,   "date": "2024-06-01", "hour": 12},   # lon out of range
        {"lat": 39.7456, "lon": -97.0892, "date": "not-a-date", "hour": 12},   # invalid date
    ],
)
async def test_forecast_range_rejects_invalid_inputs(
    client: AsyncClient, params: dict
) -> None:
    response = await client.get("/api/v1/forecasts/range", params=params)
    assert response.status_code == 422
