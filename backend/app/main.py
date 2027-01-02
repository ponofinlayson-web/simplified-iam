"""FastAPI application: lifespan (bootstrap admin, migrations, scheduler), SPA mount."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Any

from alembic.config import Config
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.audit import append_audit
from app.core.bootstrap import admin_count, bootstrap_admin
from app.core.metrics import observe_request, route_template
from app.core.metrics import render as render_metrics
from app.core.scheduler import start_scheduler
from app.core.secrets import reencrypt_plaintext
from app.core.settings import get_settings
from app.core.version import get_version
from app.db import SessionLocal, engine, get_db, ping
from app.routers import (
    access_profiles,
    accounts,
    api_keys,
    audit,
    auth,
    auth_settings,
    automation,
    business_roles,
    campaign_evidence,
    campaign_export,
    campaign_items,
    campaign_templates,
    campaigns,
    catalog,
    catalog_admin,
    dashboard,
    delegations,
    email,
    entitlements,
    entra_auth,
    identities,
    identity_profiles,
    integrations,
    launch_links,
    lifecycle,
    notification_rules,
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
    role_certifications,
    routing,
    saved_views,
    search,
    setup,
    sod,
    source_export_schemas,
    source_files,
    source_presets,
    sources,
    syncs,
    time_bound,
    ui_settings,
    users,
    violations,
    webhooks,
    who_has,
)
from app.routers import settings as settings_router
from app.services.campaign_errors import CampaignError
from app.services.precedence import repair_scalar_columns

logger = logging.getLogger("simplified-iam")

APP_VERSION = get_version()

# Packed "SIA_MIGR" as a bigint: the PostgreSQL advisory lock that serialises Alembic across
# replicas starting at once. SQLite needs no explicit lock — its file lock plus the busy_timeout
# pragma (see ``app/db``) already serialise writers.
MIGRATION_LOCK_KEY = 0x5349415F4D494752

# Tuned to the built SPA: no inline scripts, inline styles allowed (React), data: images for
# icons, and same-origin API/static only. Vite's dev server is unaffected (the middleware only
# runs inside FastAPI, not the Vite proxy).
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
    "form-action 'self'"
)


def _is_secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


async def _apply_migrations(migration_engine: AsyncEngine | None = None) -> None:
    """Run Alembic migrations to head at startup (idempotent, inside the running loop)."""
    settings = get_settings()
    if not settings.run_migrations:
        logger.info("SIA_RUN_MIGRATIONS is false; skipping migrations")
        return
    config = Config("alembic.ini")
    target = migration_engine or engine
    # configparser treats "%" as an interpolation marker; a percent-encoded URL (a Windows
    # SQLite path renders as sqlite:///C%3A%5C...) would otherwise raise "invalid
    # interpolation syntax". Escape "%" so it survives the config round-trip unchanged.
    config.set_main_option(
        "sqlalchemy.url",
        str(target.url).replace("sqlite+aiosqlite", "sqlite").replace("%", "%%"),
    )
    async with target.connect() as connection:
        if connection.dialect.name == "postgresql":
            # pg_advisory_lock is session-scoped, but execute() autobegins a transaction that
            # would stay open and wrap the run_sync migration transaction below (then be rolled
            # back when the connection context exits, wiping the whole upgrade). Commit the lock
            # SELECT so the migration transaction below is independent.
            await connection.execute(
                text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY}
            )
            await connection.commit()
        try:
            await connection.run_sync(partial(_upgrade_sync, config))
        finally:
            if connection.dialect.name == "postgresql":
                await connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY}
                )
                await connection.commit()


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
        try:
            reencrypted = await reencrypt_plaintext(session)
            if reencrypted:
                await append_audit(
                    session,
                    actor="system",
                    action="secrets.reencrypt",
                    entity_type="secrets",
                    entity_id=None,
                    details={"count": reencrypted},
                )
                await session.commit()
        except Exception:  # noqa: BLE001 - a sweep failure must never block boot
            logger.exception("Secret re-encryption sweep failed; continuing")
            await session.rollback()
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


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):  # noqa: ANN001, ANN201
    """Record one request metric (excludes the metrics endpoint itself)."""
    started = time.monotonic()
    response = await call_next(request)
    if request.url.path != "/metrics":
        observe_request(
            request.method,
            route_template(request),
            response.status_code,
            time.monotonic() - started,
        )
    return response


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):  # noqa: ANN001, ANN201
    """Apply the hardening headers to every response."""
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["X-Frame-Options"] = "DENY"
    if get_settings().hsts_on and _is_secure(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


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
app.include_router(auth_settings.router)
app.include_router(setup.router)
app.include_router(dashboard.router)
# Registered before ``sources`` so /api/sources/presets is not shadowed by /{source_id}.
app.include_router(source_presets.router)
app.include_router(source_export_schemas.router)
app.include_router(sources.router)
app.include_router(source_files.router)
app.include_router(accounts.router)
app.include_router(entitlements.router)
app.include_router(who_has.router)
app.include_router(syncs.router)
app.include_router(precedence.recompute_router)
app.include_router(precedence.router)
app.include_router(identities.router)
app.include_router(identity_profiles.router)
app.include_router(access_profiles.router)
app.include_router(business_roles.router)
app.include_router(role_certifications.router)
app.include_router(campaigns.router)
app.include_router(campaign_items.router)
app.include_router(campaign_evidence.router)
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
app.include_router(notification_rules.router)
app.include_router(notifications.router)
app.include_router(sod.router)
app.include_router(violations.router)
app.include_router(risk.router)
app.include_router(lifecycle.router)
app.include_router(automation.router)
app.include_router(delegations.router)
app.include_router(time_bound.router)
app.include_router(search.router)
app.include_router(webhooks.router)
app.include_router(api_keys.router)
app.include_router(integrations.router)
app.include_router(launch_links.router)
app.include_router(saved_views.router)
app.include_router(ui_settings.router)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    """Liveness/readiness probe."""
    async with SessionLocal() as session:
        await ping(session)
    return {"status": "ok", "version": APP_VERSION, "app": get_settings().app_name}


@app.get("/metrics", include_in_schema=False)
async def metrics(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Prometheus text exposition (not part of the SPA; excluded from request metrics)."""
    settings = get_settings()
    if not settings.metrics_enabled:
        raise HTTPException(status_code=404, detail="Not found")
    if settings.metrics_token:
        header = request.headers.get("authorization", "")
        if header != f"Bearer {settings.metrics_token}":
            raise HTTPException(status_code=401, detail="Unauthorized")
    return Response(await render_metrics(db), media_type="text/plain; version=0.0.4")


dist_dir = Path(get_settings().frontend_dist).resolve()
if not dist_dir.exists():
    dist_dir = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if dist_dir.exists():
    app.mount("/assets", StaticFiles(directory=dist_dir / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def spa(full_path: str):
    """Serve the SPA (or a real file) for any non-API path.

    Registered unconditionally so every unknown non-API path collapses to this one
    route template (``/{full_path:path}``) and metrics cardinality stays bounded, even
    on a checkout with no frontend build. With no build present it just 404s.
    """
    if full_path.startswith("api/"):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    if not dist_dir.exists():
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    candidate = dist_dir / full_path
    if full_path and candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(dist_dir / "index.html")
