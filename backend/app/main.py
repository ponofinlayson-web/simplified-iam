"""FastAPI application: lifespan (bootstrap admin, migrations, scheduler), SPA mount."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: F401

from app.core.bootstrap import bootstrap_admin
from app.core.settings import get_settings
from app.db import SessionLocal, ping
from app.routers import (
    access_profiles,
    accounts,
    audit,
    auth,
    dashboard,
    entitlements,
    identities,
    identity_profiles,
    setup,
    source_files,
    sources,
    syncs,
    users,
)
from app.routers import settings as settings_router
from app.services.sync_service import start_scheduler

logger = logging.getLogger("simplified-iam")

APP_VERSION = "0.1.0"


async def _apply_migrations() -> None:
    """Run Alembic migrations to head at startup (idempotent)."""
    from alembic.config import Config

    from alembic import command

    config = Config("alembic.ini")
    command.upgrade(config, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await _apply_migrations()
    async with SessionLocal() as session:
        await bootstrap_admin(session)
        await ping(session)
    scheduler = None
    if settings.scheduler_enabled:
        scheduler = start_scheduler(settings.scheduler_tick_seconds)
    logger.info("Simplified-IAM %s ready (env=%s)", APP_VERSION, settings.env)
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.cancel()


app = FastAPI(
    title=get_settings().app_name,
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)

if get_settings().cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
if get_settings().trusted_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=get_settings().trusted_hosts)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Normalize unexpected errors to the documented {detail} shape."""
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.include_router(auth.router)
app.include_router(setup.router)
app.include_router(dashboard.router)
app.include_router(sources.router)
app.include_router(source_files.router)
app.include_router(accounts.router)
app.include_router(entitlements.router)
app.include_router(syncs.router)
app.include_router(identities.router)
app.include_router(identity_profiles.router)
app.include_router(access_profiles.router)
app.include_router(audit.router)
app.include_router(users.router)
app.include_router(settings_router.router)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    """Liveness/readiness probe."""
    async with SessionLocal() as session:
        await ping(session)
    return {"status": "ok", "version": APP_VERSION, "app": get_settings().app_name}


dist_dir = Path(get_settings().frontend_dist).resolve()
if not dist_dir.exists():
    dist_dir = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if dist_dir.exists():
    app.mount("/assets", StaticFiles(directory=dist_dir / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        """Serve the SPA (or a real file) for any non-API path."""
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        candidate = dist_dir / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(dist_dir / "index.html")
