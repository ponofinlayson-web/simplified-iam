"""Dedicated scheduler worker: run migrations once, then only the scheduler loop.

The compose ``worker`` overlay runs this entry point with ``SIA_SCHEDULER_ENABLED`` irrelevant —
the worker is the scheduler, so it always starts the registry. It never serves HTTP, so two
``app`` replicas and one ``worker`` produce exactly one scheduler without any double work.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from app.core.audit import append_audit
from app.core.bootstrap import admin_count, bootstrap_admin
from app.core.scheduler import start_scheduler
from app.core.secrets import reencrypt_plaintext
from app.core.settings import get_settings
from app.core.version import get_version
from app.db import SessionLocal, ping

logger = logging.getLogger("simplified-iam.worker")


async def _prepare() -> None:
    """Migrations + bootstrap + secret sweep, mirroring the HTTP app's lifespan."""
    from app.main import _apply_migrations

    await _apply_migrations()
    async with SessionLocal() as session:
        await bootstrap_admin(session)
        admin_exists = await admin_count(session) > 0
        await ping(session)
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
    get_settings().validate_secrets(admin_exists=admin_exists)


async def run() -> None:
    """Run the scheduler loop until cancelled (the worker's entire job)."""
    settings = get_settings()
    await _prepare()
    task = start_scheduler(settings.scheduler_tick_seconds)
    logger.info("Simplified-IAM worker %s ready (env=%s)", get_version(), settings.env)
    await task


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
