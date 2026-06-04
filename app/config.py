"""
Application configuration via environment variables and a JSON locations file.

Environment variables (can be set in .env or passed to Docker):
  POLL_INTERVAL_MINUTES  - How often to poll NWS (default: 60)
  DATABASE_URL           - SQLAlchemy connection string
  NWS_API_USER_AGENT     - Required User-Agent header for weather.gov
  LOCATIONS_CONFIG_FILE  - Path to JSON file listing tracked locations
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class LocationConfig(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0, description="Latitude")
    lon: float = Field(..., ge=-180.0, le=180.0, description="Longitude")

    @field_validator("lat", "lon", mode="before")
    @classmethod
    def coerce_to_float(cls, v: Any) -> float:
        return float(v)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    host: str = "0.0.0.0"
    port: int = 8000

    database_url: str = "sqlite+aiosqlite:///data/forecasts.db"

    poll_interval_minutes: int = Field(default=60, ge=1, le=1440)

    nws_api_base_url: str = "https://api.weather.gov"
    nws_api_user_agent: str = "WeatherForecastTracker/1.0 (github.com/example/weather-tracker)"
    nws_request_timeout: int = Field(default=30, ge=5, le=120)
    nws_max_retries: int = Field(default=3, ge=1, le=10)

    locations_config_file: str = "config/locations.json"

    def load_locations(self) -> list[LocationConfig]:
        """
        Parse the locations config file. Supports both single-location and
        multi-location formats:

          Single:  {"location": {"lat": "39.7456", "lon": "-97.0892"}}
          Multi:   {"locations": [{"lat": "39.7456", "lon": "-97.0892"}, ...]}
        """
        path = Path(self.locations_config_file)
        if not path.exists():
            logger.warning("Locations config file not found at '%s'", path)
            return []

        with path.open() as fh:
            data: dict[str, Any] = json.load(fh)

        if "locations" in data:
            raw_locations = data["locations"]
        elif "location" in data:
            raw_locations = [data["location"]]
        else:
            raise ValueError(
                f"'{path}' must contain a 'location' or 'locations' key"
            )

        parsed = [LocationConfig(**loc) for loc in raw_locations]
        logger.debug("Loaded %d location(s) from '%s'", len(parsed), path)
        return parsed


settings = Settings()
