"""
Background polling scheduler.

Uses APScheduler's AsyncIOScheduler so jobs run on the same event loop as
FastAPI without spawning threads. A single shared WeatherGovClient instance
is reused across poll cycles to benefit from httpx connection pooling.

The scheduler executes an immediate poll on startup so that the first set of
forecast data is available without waiting a full interval.
"""

from __future__ import annotations

import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.database import AsyncSessionLocal
from app.services.forecast_service import ForecastService
from app.services.weather_client import WeatherGovClient

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None
_http_client: Optional[WeatherGovClient] = None


async def _poll_all_locations() -> None:
    """
    Single scheduler job: iterate configured locations and persist a fresh
    forecast snapshot for each one. Errors within one location don't abort
    the others — ForecastService handles per-location exception logging.
    """
    locations = settings.load_locations()
    if not locations:
        logger.warning("No locations configured; skipping poll cycle")
        return

    logger.info("Starting poll cycle for %d location(s)", len(locations))
    async with AsyncSessionLocal() as session:
        service = ForecastService(session, _http_client)
        for loc in locations:
            await service.collect_forecasts(loc)
    logger.info("Poll cycle complete")


async def start_scheduler() -> None:
    """Initialise and start the APScheduler background scheduler."""
    global _scheduler, _http_client

    _http_client = WeatherGovClient()

    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        _poll_all_locations,
        trigger=IntervalTrigger(minutes=settings.poll_interval_minutes),
        id="nws_poll",
        name="Poll NWS hourly forecasts",
        replace_existing=True,
        max_instances=1,          # prevent overlapping runs if a poll is slow
        misfire_grace_time=60,    # tolerate up to 60s of scheduler lag
    )
    _scheduler.start()

    logger.info(
        "Scheduler started; polling NWS every %d minute(s)",
        settings.poll_interval_minutes,
    )

    # Fire an immediate poll so data is available from the first request
    await _poll_all_locations()


async def stop_scheduler() -> None:
    """Gracefully shut down the scheduler and close the shared HTTP client."""
    global _scheduler, _http_client

    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")

    if _http_client:
        await _http_client.aclose()
        _http_client = None
