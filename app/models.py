"""
SQLAlchemy ORM models for the weather forecast data store.

Schema design:
  Location          - A lat/lon coordinate pair being tracked. Caches the NWS
                      gridpoint metadata so we don't re-fetch it on every poll.
  ForecastSnapshot  - One complete retrieval of hourly forecast data for a
                      location at a specific moment in time.
  HourlyForecast    - A single hourly temperature period within a snapshot.
                      All datetimes are stored in UTC (no tzinfo).
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)

    # NWS gridpoint metadata - cached here to avoid a /points round-trip on
    # every poll cycle. Only needs refreshing if the grid assignment changes,
    # which is extremely rare.
    grid_wfo: Mapped[Optional[str]] = mapped_column(String(10))   # Weather Forecast Office ID
    grid_x: Mapped[Optional[int]] = mapped_column(Integer)
    grid_y: Mapped[Optional[int]] = mapped_column(Integer)
    forecast_hourly_url: Mapped[Optional[str]] = mapped_column(String(512))

    snapshots: Mapped[List["ForecastSnapshot"]] = relationship(
        back_populates="location", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("lat", "lon", name="uq_location_coords"),)

    def __repr__(self) -> str:
        return f"<Location id={self.id} lat={self.lat} lon={self.lon}>"


class ForecastSnapshot(Base):
    """One complete retrieval of NWS hourly forecast data for a location."""

    __tablename__ = "forecast_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    location_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("locations.id", ondelete="CASCADE"), nullable=False
    )
    # When the NWS API was called (UTC, no tzinfo)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    location: Mapped["Location"] = relationship(back_populates="snapshots")
    forecasts: Mapped[List["HourlyForecast"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_snapshot_location_retrieved", "location_id", "retrieved_at"),
    )

    def __repr__(self) -> str:
        return f"<ForecastSnapshot id={self.id} retrieved_at={self.retrieved_at}>"


class HourlyForecast(Base):
    """Individual hourly temperature forecast period within a snapshot."""

    __tablename__ = "hourly_forecasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("forecast_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    # The hour being forecast (UTC, no tzinfo). All NWS local times are
    # converted to UTC before storage.
    forecast_time_utc: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    # NWS returns "F" for Fahrenheit or "C" for Celsius
    temperature_unit: Mapped[str] = mapped_column(String(1), nullable=False)

    snapshot: Mapped["ForecastSnapshot"] = relationship(back_populates="forecasts")

    __table_args__ = (
        Index("ix_hourly_snapshot_time", "snapshot_id", "forecast_time_utc"),
    )

    def __repr__(self) -> str:
        return (
            f"<HourlyForecast id={self.id} time={self.forecast_time_utc} "
            f"temp={self.temperature}{self.temperature_unit}>"
        )
