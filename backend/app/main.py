"""FastAPI application: lifespan (bootstrap admin, migrations, scheduler), SPA mount."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any

from alembic.config import Config
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.bootstrap import admin_count, bootstrap_admin
from app.core.scheduler import start_scheduler
from app.core.settings import get_settings
from app.core.version import get_version
from app.db import SessionLocal, engine, ping
from app.routers import (
    access_profiles,
    accounts,
    audit,
    auth,
    campaign_export,
    campaign_items,
    campaign_templates,
    campaigns,
    catalog,
    catalog_admin,
    dashboard,
    email,
    entitlements,
    entra_auth,
    identities,
    identity_profiles,
    notifications,
    overrides,
    policies,
    precedence,
    remediation,
    reports,
    request_approvals,
    requests,
    reviews,
    risk,
    routing,
    setup,
    sod,
    source_files,
    source_presets,
    sources,
    syncs,
    users,
    violations,
)
from app.routers import settings as settings_router
from app.services.campaign_errors import CampaignError
from app.services.precedence import repair_scalar_columns

logger = logging.getLogger("simplified-iam")

APP_VERSION = get_version()


async def _apply_migrations(migration_engine: AsyncEngine | None = None) -> None:
    """Run Alembic migrations to head at startup (idempotent, inside the running loop)."""
    config = Config("alembic.ini")
    target = migration_engine or engine
    config.set_main_option("sqlalchemy.url", str(target.url).replace("sqlite+aiosqlite", "sqlite"))
    async with target.connect() as connection:
        await connection.run_sync(partial(_upgrade_sync, config))


def _upgrade_sync(config: Config, connection) -> None:  # noqa: ANN001
    """Apply all pending migrations on a synchronous connection (called via run_sync)."""
    from alembic.runtime.environment import EnvironmentContext
    from alembic.script import ScriptDirectory

    def _run(rev, context):  # noqa: ANN001, ARG001
        return ScriptDirectory.from_config(config)._upgrade_revs("head", rev)  # type: ignore[attr-defined]

    script = ScriptDirectory.from_config(config)
    with EnvironmentContext(config, script, fn=_run) as env:
        env.configure(connection=connection, render_as_batch=True)
        with env.begin_transaction():
            env.run_migrations()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await _apply_migrations()
    async with SessionLocal() as session:
        await bootstrap_admin(session)
        admin_exists = await admin_count(session) > 0
        await ping(session)
        try:
            await repair_scalar_columns(session)
        except Exception:  # noqa: BLE001 - a repair failure must never block boot
            logger.exception("Identity attribute repair on boot failed; continuing")
    settings.validate_secrets(admin_exists=admin_exists)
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


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return actionable validation errors without echoing the rejected input.

    Pydantic's default body includes ``input``, which for a source payload can contain a
    connector secret pasted into the wrong field. Only the location and the message are
    returned, in the ``{detail: [{loc, msg, type}]}`` shape the SPA already renders.
    """
    errors = [
        {
            "loc": [str(part) for part in item.get("loc", ())],
            "msg": item.get("msg", "Invalid value"),
            "type": item.get("type", "value_error"),
        }
        for item in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(CampaignError)
async def campaign_error_handler(request: Request, exc: CampaignError) -> JSONResponse:
    """Map campaign rule violations to their HTTP status with the documented {detail} shape."""
    content: dict[str, Any] = {"detail": exc.detail}
    if exc.code:
        content["code"] = exc.code
    return JSONResponse(status_code=exc.status_code, content=content)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Normalize unexpected errors to the documented {detail} shape."""
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.include_router(auth.router)
app.include_router(entra_auth.router)
app.include_router(setup.router)
app.include_router(dashboard.router)
# Registered before ``sources`` so /api/sources/presets is not shadowed by /{source_id}.
app.include_router(source_presets.router)
app.include_router(sources.router)
app.include_router(source_files.router)
app.include_router(accounts.router)
app.include_router(entitlements.router)
app.include_router(syncs.router)
app.include_router(precedence.recompute_router)
app.include_router(precedence.router)
app.include_router(identities.router)
app.include_router(identity_profiles.router)
app.include_router(access_profiles.router)
app.include_router(campaigns.router)
app.include_router(campaign_items.router)
app.include_router(campaign_export.router)
app.include_router(campaign_templates.router)
app.include_router(reports.router)
app.include_router(catalog.router)
app.include_router(catalog_admin.router)
app.include_router(reviews.router)
app.include_router(audit.router)
app.include_router(users.router)
app.include_router(email.router)
app.include_router(settings_router.router)
app.include_router(routing.router)
app.include_router(remediation.router)
app.include_router(overrides.router)
app.include_router(request_approvals.router)
app.include_router(requests.router)
app.include_router(policies.router)
app.include_router(notifications.router)
app.include_router(sod.router)
app.include_router(violations.router)
app.include_router(risk.router)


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
