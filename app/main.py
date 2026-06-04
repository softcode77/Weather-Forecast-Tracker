"""
Application entry point.

The lifespan context manager handles startup and shutdown:
  - Startup: initialise the database schema, then start the background
    polling scheduler (which also fires an immediate NWS data collection).
  - Shutdown: gracefully drain the scheduler and close the HTTP client pool.
"""

import logging
import sys
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import uvicorn
from fastapi import FastAPI, Depends
from fastapi.responses import FileResponse
from pathlib import Path
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession
from app.services.forecast_service import ForecastService
from app.schemas import HealthResponse
from app.config import settings
from app.database import init_db
from app.services.scheduler import start_scheduler, stop_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("=== Weather Forecast Tracker starting up ===")
    await init_db()
    await start_scheduler()
    yield
    logger.info("=== Weather Forecast Tracker shutting down ===")
    await stop_scheduler()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Weather Forecast Tracker",
        description=(
            "Tracks variation in NWS hourly temperature forecasts over time for "
            "configured locations. Exposes an API to query the highest and lowest "
            "forecast ever recorded for any location/date/hour combination."
        ),
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    app.include_router(router, prefix="/api/v1")

    @app.get("/", include_in_schema=False)
    async def root() -> FileResponse:
        """Serve the bundled demo HTML at the project `app/static/demo.html` path."""
        # `app/main.py` lives in the `app` package — static file is at app/static/demo.html
        demo_path = Path(__file__).resolve().parent / "static" / "demo.html"
        return FileResponse(str(demo_path))

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["Operations"],
        summary="Service liveness and database statistics (root)",
    )
    async def root_health(db: AsyncSession = Depends(get_db)) -> HealthResponse:
        """Expose the same health information at `/health` as `/api/v1/health`."""
        service = ForecastService(db)
        stats = await service.get_stats()
        return HealthResponse(status="ok", **stats)
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )
