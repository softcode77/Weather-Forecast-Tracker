"""
Shared pytest fixtures.

The scheduler is patched out in all tests so that no real NWS API calls are
made during the test suite. Each test function gets its own in-memory SQLite
database, so tests are fully isolated from each other.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database import get_db
from app.main import create_app
from app.models import Base

_TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture()
async def db_engine():
    """In-memory SQLite engine with schema pre-created."""
    engine = create_async_engine(
        _TEST_DB_URL,
        connect_args={"check_same_thread": False},
        # StaticPool reuses the same in-memory connection across async calls
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    await engine.dispose()


@pytest.fixture()
async def db_session(db_engine):
    """Transactionless session for seeding test data directly."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest.fixture()
async def client(db_session):
    """
    Async HTTP test client wired to a fresh in-memory database.
    The scheduler start/stop hooks are no-ops so no real API calls happen.
    """
    with (
        patch("app.main.start_scheduler", new_callable=AsyncMock),
        patch("app.main.stop_scheduler", new_callable=AsyncMock),
    ):
        app = create_app()

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        yield ac
