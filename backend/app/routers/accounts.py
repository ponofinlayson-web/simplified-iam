"""Account endpoints: global list, manual link/unlink."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.account import Account
from app.models.identity import Identity
from app.models.source import DataSource
from app.schemas.source import AccountOut, LinkRequest
from app.services.correlation import link_account, unlink_account

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _account_out(row: Account, source_name: str | None = None) -> AccountOut:
    return AccountOut(
        id=row.id,
        source_id=row.source_id,
        native_id=row.native_id,
        account_name=row.account_name,
        display_name=row.display_name,
        email=row.email,
        is_active=row.is_active,
        is_orphan=row.is_orphan,
        identity_id=row.identity_id,
        last_seen_at=row.last_seen_at,
        entitlements=[entitlement.name for entitlement in row.entitlements],
    )


@router.get("", response_model=list[AccountOut])
async def list_accounts(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_id: int | None = Query(default=None),
    uncorrelated: bool | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AccountOut]:
    """List accounts with optional source/orphan filters."""
    query = select(Account)
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    if uncorrelated:
        query = query.where(Account.identity_id.is_(None))
    if q:
        query = query.where(
            (Account.account_name.ilike(f"%{q}%"))
            | (Account.email.ilike(f"%{q}%"))
            | (Account.native_id.ilike(f"%{q}%"))
        )
    rows = (
        (await db.execute(query.order_by(Account.id).limit(limit).offset(offset))).scalars().all()
    )
    return [_account_out(row) for row in rows]


@router.get("/count")
async def count_accounts(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    source_id: int | None = Query(default=None),
    uncorrelated: bool | None = Query(default=None),
) -> dict[str, Any]:
    """Return account counts for pagination footers."""
    query = select(func.count()).select_from(Account)
    if source_id is not None:
        query = query.where(Account.source_id == source_id)
    if uncorrelated:
        query = query.where(Account.identity_id.is_(None))
    return {"total": int(await db.scalar(query) or 0)}


@router.get("/{account_id}", response_model=AccountOut)
async def get_account(
    account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> AccountOut:
    """Return one account."""
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return _account_out(account)


@router.post("/{account_id}/link", response_model=AccountOut)
async def link(
    account_id: int,
    payload: LinkRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AccountOut:
    """Manually link an account to an identity."""
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    identity = await db.get(Identity, payload.identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    before = account.identity_id
    await link_account(db, account, identity)
    source = await db.get(DataSource, account.source_id)
    await append_audit(
        db,
        actor=admin.username,
        action="account.link",
        entity_type="account",
        entity_id=account.id,
        details={
            "native_id": account.native_id,
            "source": source.name if source else None,
            "identity": identity.username,
            "previous_identity_id": before,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(account)
    return _account_out(account)


@router.post("/{account_id}/unlink", response_model=AccountOut)
async def unlink(
    account_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AccountOut:
    """Manually unlink an account from its identity."""
    account = await db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    previous = account.identity_id
    await unlink_account(db, account)
    source = await db.get(DataSource, account.source_id)
    await append_audit(
        db,
        actor=admin.username,
        action="account.unlink",
        entity_type="account",
        entity_id=account.id,
        details={
            "native_id": account.native_id,
            "source": source.name if source else None,
            "previous_identity_id": previous,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(account)
    return _account_out(account)
