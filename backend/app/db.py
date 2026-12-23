"""Async database engine, declarative base and session dependency."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.settings import get_settings


def create_engine_for(url: str) -> AsyncEngine:
    """Create an async engine, applying SQLite-specific pragmas."""
    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        raw = url.split("///", 1)[1] if "///" in url else ""
        if raw and raw != ":memory:":
            Path(raw).parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(
        url,
        echo=False,
        future=True,
        connect_args={"check_same_thread": False} if is_sqlite else {},
    )
    if is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _record):  # pragma: no cover - driver hook
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.close()

    return engine


engine = create_engine_for(get_settings().database_url)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    """Base class for all ORM models."""


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield a database session (transaction committed by the caller)."""
    async with SessionLocal() as session:
        yield session


async def ping(db: AsyncSession) -> bool:
    """Check database connectivity with a trivial query."""
    await db.execute(text("SELECT 1"))
    return True
