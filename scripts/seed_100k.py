#!/usr/bin/env python3
"""Seed generator for the Phase U 100k-identity performance target.

Insert 100,000 identities plus representative accounts/entitlements directly into Postgres via
the app's own SQLAlchemy models. Run inside the app container with the app interpreter so the
models import, pointing ``SIA_DATABASE_URL`` at the scale database:

    docker cp scripts/seed_100k.py <app>:/tmp/
    docker exec -e SIA_DATABASE_URL=postgresql+asyncpg://sia:sia@db:5432/sia \
        <app> /app/.venv/bin/python /tmp/seed_100k.py --count 100000

Batch size is tuned for asyncpg executemany; SQLite is "correct, not tuned for 100k" and is not
the intended target.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import time

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import create_engine_for
from app.models.account import Account
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.source import DataSource

BATCH = 10_000


def _engine_url() -> str:
    return os.environ.get("SIA_DATABASE_URL", "postgresql+asyncpg://sia:sia@db:5432/sia")


async def seed(count: int) -> None:
    engine = create_engine_for(_engine_url())
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    started = time.monotonic()

    async with session_factory() as session:
        # A single source hosts every account/entitlement.
        source = await session.scalar(select(DataSource).where(DataSource.name == "Scale feed"))
        if source is None:
            source = DataSource(
                name="Scale feed",
                description="Phase U 100k-identity load fixture",
                source_type="delimited_file",
                is_authoritative=True,
            )
            session.add(source)
            await session.flush()

        # Clear any previous run of the same fixture (idempotent re-seed).
        await session.execute(delete(Account).where(Account.source_id == source.id))
        await session.execute(delete(Entitlement).where(Entitlement.source_id == source.id))
        await session.execute(delete(Identity).where(Identity.username.like("load-%")))
        await session.commit()

        identity_ids: list[int] = []
        for base in range(0, count, BATCH):
            rows = []
            for index in range(base, min(base + BATCH, count)):
                num = index + 1
                rows.append(
                    {
                        "username": f"load-{num:06d}",
                        "email": f"load-{num:06d}@example.com",
                        "display_name": f"Load User {num}",
                        "first_name": "Load",
                        "last_name": f"User {num}",
                        "department": "Engineering" if num % 3 else "Sales",
                        "lifecycle_state": "active",
                        "is_active": True,
                        "attributes": {"seed": "phase-u"},
                    }
                )
            result = await session.execute(insert(Identity).returning(Identity.id), rows)
            await session.commit()
            identity_ids.extend(row[0] for row in result.all())

        # One account and two entitlements per identity (representative correlation load).
        account_rows = []
        entitlement_rows = []
        for index, identity_id in enumerate(identity_ids):
            num = index + 1
            account_rows.append(
                {
                    "source_id": source.id,
                    "native_id": f"load-{num:06d}",
                    "account_name": f"load-{num:06d}@example.com",
                    "email": f"load-{num:06d}@example.com",
                    "identity_id": identity_id,
                    "is_orphan": False,
                    "attributes": {"seed": "phase-u"},
                }
            )
            entitlement_rows.append(
                {
                    "source_id": source.id,
                    "name": f"load-group-{num:06d}",
                    "entitlement_type": "group",
                }
            )
            entitlement_rows.append(
                {"source_id": source.id, "name": f"load-role-{num:06d}", "entitlement_type": "role"}
            )
        for base in range(0, len(account_rows), BATCH):
            await session.execute(insert(Account), account_rows[base : base + BATCH])
            await session.commit()
        for base in range(0, len(entitlement_rows), BATCH):
            await session.execute(insert(Entitlement), entitlement_rows[base : base + BATCH])
            await session.commit()

        elapsed = time.monotonic() - started
        identities = int(await session.scalar(select(func.count()).select_from(Identity)) or 0)
        accounts = int(await session.scalar(select(func.count()).select_from(Account)) or 0)
        entitlements = int(await session.scalar(select(func.count()).select_from(Entitlement)) or 0)
        print(
            f"seeded {identities} identities / {accounts} accounts / {entitlements} entitlements "
            f"in {elapsed:.1f}s"
        )

    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100_000)
    args = parser.parse_args()
    asyncio.run(seed(args.count))


if __name__ == "__main__":
    main()
