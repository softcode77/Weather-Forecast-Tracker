"""
API route definitions.

All endpoints are read-only from a weather data perspective; the write path
(NWS polling) is handled exclusively by the background scheduler.

Endpoints:
  GET /api/v1/health            - Liveness + DB statistics
  GET /api/v1/locations         - Currently configured tracked locations
  GET /api/v1/forecasts/range   - Min/max historical forecast for a slot
"""

import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.schemas import ForecastRangeResponse, HealthResponse, TrackedLocationsResponse
from app.services.forecast_service import ForecastService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["Operations"],
    summary="Service liveness and database statistics",
)
async def health_check(db: AsyncSession = Depends(get_db)) -> HealthResponse:
    """Returns HTTP 200 when the service is alive. Includes high-level DB stats."""
    service = ForecastService(db)
    stats = await service.get_stats()
    return HealthResponse(status="ok", **stats)


@router.get(
    "/locations",
    response_model=TrackedLocationsResponse,
    tags=["Operations"],
    summary="List configured tracked locations",
)
async def list_locations() -> TrackedLocationsResponse:
    """Returns the locations currently loaded from the config file."""
    locations = settings.load_locations()
    return TrackedLocationsResponse(
        locations=[{"lat": loc.lat, "lon": loc.lon} for loc in locations],
        poll_interval_minutes=settings.poll_interval_minutes,
    )


@router.get(
    "/forecasts/range",
    response_model=ForecastRangeResponse,
    tags=["Forecasts"],
    summary="Highest and lowest ever-recorded forecast for a location/date/hour",
    responses={
        404: {"description": "No forecast data found for the specified parameters"},
    },
)
async def get_forecast_range(
    lat: float = Query(..., ge=-90.0, le=90.0, description="Latitude of the location"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Longitude of the location"),
    date: date = Query(..., description="Calendar date in YYYY-MM-DD format (UTC)"),
    hour: int = Query(..., ge=0, le=23, description="UTC hour of day (0–23)"),
    db: AsyncSession = Depends(get_db),
) -> ForecastRangeResponse:
    """
    Queries all forecast snapshots stored for the given location and returns
    the **highest** and **lowest** temperature values ever recorded for the
    specified date and UTC hour across all historical snapshots.

    This allows callers to see how much forecast uncertainty existed for a
    given future hour — i.e. the spread between the best and worst prediction.
    """
    service = ForecastService(db)
    result = await service.get_temperature_range(lat, lon, date, hour)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No forecast data found for ({lat}, {lon}) "
                f"on {date} at {hour:02d}:00 UTC. "
                "Ensure the location is configured and the service has completed at least one poll."
            ),
        )

    return ForecastRangeResponse(
        lat=lat,
        lon=lon,
        forecast_date=date,
        hour=hour,
        highest_temperature=result["highest"],
        lowest_temperature=result["lowest"],
        temperature_unit=result["temperature_unit"],
        observation_count=result["observation_count"],
    )
