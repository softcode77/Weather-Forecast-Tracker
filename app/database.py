"""
Async SQLAlchemy engine and session factory.

SQLite is used as the local datastore. NullPool is intentional: SQLite's
file-locking model makes connection reuse across async tasks unreliable, so
we open and close a connection per session instead.
"""

import logging
from pathlib import Path
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import settings
from app.models import Base

logger = logging.getLogger(__name__)

engine = create_async_engine(
    settings.database_url,
    echo=False,
    poolclass=NullPool,
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def init_db() -> None:
    """Create all tables if they don't already exist."""
    _ensure_data_dir()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database initialized at '%s'", settings.database_url)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that provides a transactional database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _ensure_data_dir() -> None:
    """Create the database directory if it doesn't exist (SQLite only)."""
    url = settings.database_url
    # Strip the driver prefix to get the file path
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if url.startswith(prefix):
            relative_path = url[len(prefix):]
            if not relative_path.startswith("/"):
                Path(relative_path).parent.mkdir(parents=True, exist_ok=True)
            break
