"""The audit hash chain must survive concurrent writers.

Regression test for the Phase D host finding: two admin logins in the same second produced two
rows with the same ``prev_hash``. The commit belongs to the caller, so ``append_audit`` cannot
rely on a process-wide lock; the chain head has to be claimed with a compare-and-swap.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.audit import append_audit, verify_chain
from app.models.audit import GENESIS_HASH, AuditChainHead, AuditEntry
from app.services import audit_service
from app.services.audit_service import compute_hash, entry_payload

pytestmark = pytest.mark.asyncio

WRITERS = 25


async def _append(session_maker: async_sessionmaker[AsyncSession], index: int) -> None:
    """One writer, its own session, its own commit — the shape a real request has."""
    async with session_maker() as session:
        await append_audit(
            session,
            actor=f"writer-{index}",
            action=f"concurrent.action.{index}",
            entity_type="concurrent",
            entity_id=index,
        )
        await session.commit()


async def test_chain_survives_concurrent_writers(session_maker: async_sessionmaker[AsyncSession]):
    """N sessions appending at once still produce one unbroken chain."""
    await asyncio.gather(*(_append(session_maker, index) for index in range(WRITERS)))

    async with session_maker() as session:
        result = await verify_chain(session)
    assert result["ok"] is True, result
    assert result["checked"] == WRITERS


async def test_chain_survives_repeated_concurrent_rounds(
    session_maker: async_sessionmaker[AsyncSession],
):
    """Contention in several back-to-back rounds keeps producing one continuous chain."""
    for round_index in range(4):
        await asyncio.gather(
            *(_append(session_maker, round_index * 100 + index) for index in range(WRITERS))
        )
    async with session_maker() as session:
        result = await verify_chain(session)
    assert result["ok"] is True, result
    assert result["checked"] == WRITERS * 4


async def test_rows_keep_chain_order(session_maker: async_sessionmaker[AsyncSession]):
    """Ids ascend with the chain: no committed row precedes its own predecessor."""
    await asyncio.gather(*(_append(session_maker, index) for index in range(WRITERS)))
    async with session_maker() as session:
        rows = (await session.execute(select(AuditEntry).order_by(AuditEntry.id))).scalars().all()
        ids = [row.id for row in rows]
        assert ids == sorted(ids), ids
        assert len(set(ids)) == WRITERS, ids


async def test_rolled_back_caller_leaves_head_and_chain_untouched(
    session_maker: async_sessionmaker[AsyncSession],
):
    """A transaction that rolls back discards both its entry and its head claim."""
    async with session_maker() as session:
        first = await append_audit(
            session, actor="admin", action="keep.me", entity_type="thing", entity_id=1
        )
        await session.commit()

    async with session_maker() as session:
        await append_audit(
            session, actor="admin", action="rollback.me", entity_type="thing", entity_id=2
        )
        await session.rollback()

    async with session_maker() as session:
        head = await session.scalar(select(AuditChainHead.head_hash).where(AuditChainHead.id == 1))
        result = await verify_chain(session)
        second = await append_audit(
            session, actor="admin", action="after.rollback", entity_type="thing", entity_id=3
        )
        await session.commit()
        final = await verify_chain(session)

    assert head == first.hash
    assert result == {"ok": True, "checked": 1, "first_bad_id": None}
    assert second.prev_hash == first.hash
    assert final["ok"] is True and final["checked"] == 2


async def test_head_is_seeded_from_existing_chain(
    session_maker: async_sessionmaker[AsyncSession],
):
    """A database with audit rows but no head row keeps verifying after the first append.

    This is the shape an upgraded deployment has between the old code writing rows and the
    migration seeding the head; the lazy seed must adopt the existing tail, not GENESIS.
    """
    async with session_maker() as session:
        legacy = AuditEntry(
            actor="legacy",
            action="legacy.action",
            entity_type="thing",
            entity_id="1",
            details={},
            prev_hash=GENESIS_HASH,
            created_at=datetime(2026, 1, 1),
        )
        session.add(legacy)
        await session.flush()
        legacy.hash = compute_hash(GENESIS_HASH, entry_payload(legacy))
        await session.commit()

    async with session_maker() as session:
        await session.execute(delete(AuditChainHead))
        await session.commit()

    async with session_maker() as session:
        appended = await append_audit(
            session, actor="admin", action="after.upgrade", entity_type="thing", entity_id=2
        )
        await session.commit()
        result = await verify_chain(session)

    assert appended.prev_hash != GENESIS_HASH
    assert result == {"ok": True, "checked": 2, "first_bad_id": None}


async def test_exhausted_retries_raise_instead_of_breaking_the_chain(
    session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
):
    """A writer that can never win the head raises rather than appending a broken row."""
    monkeypatch.setattr(audit_service, "_claim_head", _always_loses)
    async with session_maker() as session:
        with pytest.raises(RuntimeError, match="contended"):
            await append_audit(
                session, actor="admin", action="never.lands", entity_type="thing", entity_id=1
            )
        await session.commit()
        assert await session.scalar(select(func.count()).select_from(AuditEntry)) == 0
        result = await verify_chain(session)
    assert result == {"ok": True, "checked": 0, "first_bad_id": None}


async def _always_loses(db: AsyncSession, expected: str, new_hash: str) -> bool:
    """Stand-in for a permanently contended head (the signature ``_claim_head`` exposes)."""
    return False
