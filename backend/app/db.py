"""Async database engine, declarative base and session dependency."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from alembic.ddl.impl import DefaultImpl
from sqlalchemy import (
    Column,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    event,
    text,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.settings import get_settings


def _wide_version_table(
    self,
    *,
    version_table: str,
    version_table_schema: str | None,
    version_table_pk: bool,
    **kw: Any,
) -> Table:
    """Alembic version table with a 255-char ``version_num``.

    Alembic's default column is ``String(32)``, which is shorter than this project's descriptive
    revision IDs (e.g. ``0012_campaign_templates_reports_scheduler``). Postgres enforces the
    length; SQLite ignores it. Patching the hook keeps every migration path (``alembic upgrade``
    and the in-process startup runner) consistent.
    """
    table = Table(
        version_table,
        MetaData(),
        Column("version_num", String(255), nullable=False),
        schema=version_table_schema,
    )
    if version_table_pk:
        table.append_constraint(PrimaryKeyConstraint("version_num", name=f"{version_table}_pkc"))
    return table


DefaultImpl.version_table_impl = _wide_version_table


def create_engine_for(url: str) -> AsyncEngine:
    """Create an async engine, applying dialect-specific pragmas and pool settings.

    - SQLite: ``foreign_keys`` and a ``busy_timeout`` so a second process waits for the file
      lock instead of failing immediately (multi-process support).
    - Postgres (asyncpg): explicit ``READ COMMITTED`` isolation (the audit-chain CAS relies on
      it) and ``pool_pre_ping`` so a stale pooled connection is replaced.
    """
    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        raw = url.split("///", 1)[1] if "///" in url else ""
        if raw and raw != ":memory:":
            Path(raw).parent.mkdir(parents=True, exist_ok=True)
    if is_sqlite:
        connect_args: dict = {"check_same_thread": False}
        engine_kwargs: dict = {}
    else:
        settings = get_settings()
        connect_args: dict = {}
        engine_kwargs = {
            "isolation_level": "READ COMMITTED",
            "pool_size": settings.pool_size,
            "max_overflow": settings.pool_max_overflow,
            "pool_pre_ping": settings.pool_pre_ping,
        }
    engine = create_async_engine(
        url,
        echo=False,
        future=True,
        connect_args=connect_args,
        **engine_kwargs,
    )
    if is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _record):  # pragma: no cover - driver hook
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 30000")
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
