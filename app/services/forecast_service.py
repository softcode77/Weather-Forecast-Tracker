"""
Business logic for collecting and querying temperature forecast data.

ForecastService is the single point of contact between the HTTP layer / scheduler
and the database. It has no knowledge of FastAPI routing or APScheduler internals.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import LocationConfig
from app.models import ForecastSnapshot, HourlyForecast, Location
from app.services.weather_client import NWSAPIError, WeatherGovClient

logger = logging.getLogger(__name__)

# Only persist forecast hours that fall within this window from retrieval time
FORECAST_WINDOW_HOURS = 72


def _to_utc_naive(iso_string: str) -> datetime:
    """
    Convert an ISO 8601 string (with any UTC offset) to a naive UTC datetime.
    NWS returns local times with offsets like '2024-01-15T14:00:00-06:00'.
    Storing naive UTC avoids SQLite timezone complexity.
    """
    dt = datetime.fromisoformat(iso_string)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


class ForecastService:
    def __init__(self, db: AsyncSession, client: Optional[WeatherGovClient] = None) -> None:
        self._db = db
        self._client = client

    async def collect_forecasts(self, loc: LocationConfig) -> None:
        """
        Fetch the current NWS hourly forecast for a location and persist a
        new ForecastSnapshot with up to 72 hours of HourlyForecast records.
        """
        if self._client is None:
            raise RuntimeError("WeatherGovClient is required to collect forecasts")

        logger.info("Polling NWS for (%.4f, %.4f)", loc.lat, loc.lon)
        now_utc = datetime.utcnow()
        window_cutoff = now_utc + timedelta(hours=FORECAST_WINDOW_HOURS)

        try:
            gridpoint_props, periods = await self._client.fetch_hourly_forecasts(
                loc.lat, loc.lon
            )
        except NWSAPIError:
            logger.exception(
                "NWS API error while fetching (%.4f, %.4f) — skipping cycle",
                loc.lat, loc.lon,
            )
            return
        except Exception:
            logger.exception(
                "Unexpected error fetching (%.4f, %.4f) — skipping cycle",
                loc.lat, loc.lon,
            )
            return

        location = await self._upsert_location(loc.lat, loc.lon, gridpoint_props)

        snapshot = ForecastSnapshot(location_id=location.id, retrieved_at=now_utc)
        self._db.add(snapshot)
        await self._db.flush()  # populate snapshot.id before bulk-inserting children

        records: List[HourlyForecast] = []
        for period in periods:
            forecast_utc = _to_utc_naive(period["startTime"])
            if forecast_utc > window_cutoff:
                # Periods are chronologically ordered; nothing beyond this is useful
                break
            records.append(
                HourlyForecast(
                    snapshot_id=snapshot.id,
                    forecast_time_utc=forecast_utc,
                    temperature=float(period["temperature"]),
                    temperature_unit=period["temperatureUnit"],
                )
            )

        self._db.add_all(records)
        await self._db.commit()
        logger.info(
            "Stored snapshot #%d with %d hourly records for (%.4f, %.4f)",
            snapshot.id, len(records), loc.lat, loc.lon,
        )

    async def _upsert_location(
        self,
        lat: float,
        lon: float,
        gridpoint_props: Dict[str, Any],
    ) -> Location:
        """Return an existing Location row or create one, refreshing gridpoint cache."""
        result = await self._db.execute(
            select(Location).where(Location.lat == lat, Location.lon == lon)
        )
        location = result.scalar_one_or_none()

        if location is None:
            location = Location(lat=lat, lon=lon)
            self._db.add(location)
            await self._db.flush()

        # Always refresh cached NWS gridpoint metadata
        location.grid_wfo = gridpoint_props.get("gridId")
        location.grid_x = gridpoint_props.get("gridX")
        location.grid_y = gridpoint_props.get("gridY")
        location.forecast_hourly_url = gridpoint_props.get("forecastHourly")

        return location

    async def get_temperature_range(
        self,
        lat: float,
        lon: float,
        target_date: date,
        hour: int,
    ) -> Optional[Dict[str, Any]]:
        """
        Return the min and max temperature ever recorded in the database for the
        given location, calendar date (UTC), and UTC hour.

        SQLite stores datetimes as strings in 'YYYY-MM-DD HH:MM:SS.ffffff' format.
        We use SQLite's built-in date() and strftime() functions to filter by
        date and hour without materialising every row.

        Returns None if no matching forecast records exist.
        """
        result = await self._db.execute(
            select(
                func.min(HourlyForecast.temperature).label("lowest"),
                func.max(HourlyForecast.temperature).label("highest"),
                HourlyForecast.temperature_unit,
                func.count().label("observation_count"),
            )
            .join(ForecastSnapshot, HourlyForecast.snapshot_id == ForecastSnapshot.id)
            .join(Location, ForecastSnapshot.location_id == Location.id)
            .where(
                Location.lat == lat,
                Location.lon == lon,
                func.date(HourlyForecast.forecast_time_utc) == target_date.isoformat(),
                cast(
                    func.strftime("%H", HourlyForecast.forecast_time_utc),
                    Integer,
                ) == hour,
            )
            .group_by(HourlyForecast.temperature_unit)
        )
        row = result.first()

        if row is None or row.observation_count == 0:
            return None

        return {
            "lowest": row.lowest,
            "highest": row.highest,
            "temperature_unit": row.temperature_unit,
            "observation_count": row.observation_count,
        }

    async def get_stats(self) -> Dict[str, Any]:
        """High-level database statistics for the health endpoint."""
        location_count = await self._db.scalar(
            select(func.count()).select_from(Location)
        )
        snapshot_count = await self._db.scalar(
            select(func.count()).select_from(ForecastSnapshot)
        )
        return {
            "locations_tracked": location_count or 0,
            "total_snapshots": snapshot_count or 0,
        }
