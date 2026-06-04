"""Pydantic request/response models for the API layer."""

from datetime import date

from pydantic import BaseModel, Field


class ForecastRangeResponse(BaseModel):
    """Response payload for the forecast range query endpoint."""

    lat: float = Field(..., description="Queried latitude")
    lon: float = Field(..., description="Queried longitude")
    forecast_date: date = Field(..., description="Queried date (UTC)")
    hour: int = Field(..., description="Queried UTC hour (0–23)")
    highest_temperature: float = Field(..., description="Highest ever-recorded forecast for this slot")
    lowest_temperature: float = Field(..., description="Lowest ever-recorded forecast for this slot")
    temperature_unit: str = Field(..., description="Temperature unit ('F' or 'C')")
    observation_count: int = Field(..., description="Number of distinct forecast snapshots contributing to this result")


class HealthResponse(BaseModel):
    """Response payload for the health/liveness endpoint."""

    status: str
    locations_tracked: int
    total_snapshots: int


class TrackedLocationsResponse(BaseModel):
    """Currently configured locations and polling cadence."""

    locations: list[dict[str, float]]
    poll_interval_minutes: int
