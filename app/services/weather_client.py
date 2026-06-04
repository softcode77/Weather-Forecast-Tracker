"""
Async client for the National Weather Service (weather.gov) API.

API flow for hourly forecasts:
  1. GET /points/{lat},{lon}
       → returns grid office (WFO), grid coordinates, and a forecastHourly URL
  2. GET {forecastHourly}
       → returns a list of hourly forecast periods for the next ~7 days

The /points response is stable for a given coordinate; it's cached on the
Location row so we only re-fetch it when the cached URL is absent.

weather.gov requirements:
  - A descriptive User-Agent header (rejections return 403 otherwise)
  - No strict rate limit is published; we back off on 429/5xx responses
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

import httpx
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import settings

logger = logging.getLogger(__name__)

# Status codes that warrant a retry rather than an immediate failure
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_STATUS_CODES
    return isinstance(exc, (httpx.TimeoutException, httpx.ConnectError))


class NWSAPIError(Exception):
    """Non-retryable error from the NWS API."""


class NWSLocationNotSupportedError(NWSAPIError):
    """
    Raised when coordinates fall outside NWS coverage.
    NWS only covers the continental US, Alaska, Hawaii, and US territories.
    """


class WeatherGovClient:
    """Stateful async HTTP client for weather.gov. Use as an async context manager."""

    def __init__(self) -> None:
        self._http = httpx.AsyncClient(
            base_url=settings.nws_api_base_url,
            headers={
                "User-Agent": settings.nws_api_user_agent,
                "Accept": "application/geo+json",
            },
            timeout=settings.nws_request_timeout,
            follow_redirects=True,
        )

    async def __aenter__(self) -> "WeatherGovClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    @retry(
        retry=retry_if_exception(_is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    async def _get(self, url: str) -> Dict[str, Any]:
        """
        Execute a GET request against the NWS API with exponential-backoff retry.
        Accepts both absolute URLs (for forecastHourly redirects) and relative paths.
        """
        if url.startswith("http"):
            response = await self._http.get(url)
        else:
            response = await self._http.get(url)
        response.raise_for_status()
        return response.json()

    async def get_gridpoint(self, lat: float, lon: float) -> Dict[str, Any]:
        """
        Fetch NWS gridpoint metadata for a coordinate pair.

        Returns the full `properties` dict, which includes the `forecastHourly`
        URL, grid office ID, and grid coordinates.

        Raises NWSLocationNotSupportedError for coordinates outside NWS coverage.
        """
        url = f"/points/{lat:.4f},{lon:.4f}"
        try:
            data = await self._get(url)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise NWSLocationNotSupportedError(
                    f"Coordinates ({lat:.4f}, {lon:.4f}) are outside NWS coverage. "
                    "NWS only covers US territories."
                ) from exc
            raise NWSAPIError(
                f"NWS /points request failed with HTTP {exc.response.status_code}"
            ) from exc

        return data["properties"]

    async def get_hourly_periods(self, forecast_hourly_url: str) -> List[Dict[str, Any]]:
        """
        Fetch hourly forecast periods from an absolute forecastHourly URL.

        Each period dict includes at minimum:
          startTime       - ISO 8601 local time with UTC offset
          temperature     - Numeric value
          temperatureUnit - 'F' or 'C'
        """
        try:
            data = await self._get(forecast_hourly_url)
        except httpx.HTTPStatusError as exc:
            raise NWSAPIError(
                f"NWS hourly forecast request failed with HTTP {exc.response.status_code}"
            ) from exc

        return data["properties"]["periods"]

    async def fetch_hourly_forecasts(
        self, lat: float, lon: float
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """
        Convenience method: resolve gridpoint then fetch hourly periods.

        Returns (gridpoint_properties, periods_list).
        """
        gridpoint_props = await self.get_gridpoint(lat, lon)
        periods = await self.get_hourly_periods(gridpoint_props["forecastHourly"])
        return gridpoint_props, periods
