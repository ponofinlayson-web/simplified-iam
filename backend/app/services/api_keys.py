"""API keys: machine principals for programmatic access (Phase Q).

A key is a sha-256 of its secret plus a **real** ``users`` row that carries the role, so every
existing RBAC dependency works unchanged. The machine user's ``password_hash`` is ``"!"`` — a
value no bcrypt verifier accepts (``verify_password`` returns False for malformed hashes), so
the account can never log in interactively; only the key authenticates it.

The plaintext secret is generated once and returned once. Only the hash and a display prefix
are stored.
"""

from __future__ import annotations

import hashlib
import re
import secrets as pysecrets
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.integrations import ApiKey
from app.models.mixins import utcnow
from app.models.user import ROLES, User

MACHINE_USER_PASSWORD_HASH = "!"  # never verifies (malformed hash -> verify_password False)
UNUSABLE_PREFIX = "svc-"


def generate_api_key() -> tuple[str, str]:
    """Return ``(secret, prefix)``. The secret is shown once; the prefix identifies the row."""
    secret = "sia_" + pysecrets.token_urlsafe(32)
    return secret, secret[:12]


def hash_api_key(secret: str) -> str:
    """sha-256 hex of the secret — the only stored form."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    return slug or "key"


async def _machine_username(db: AsyncSession, name: str) -> str:
    """A unique ``svc-<slug>`` username (SQLite reuses ids; uniqueness comes from the suffix)."""
    base = UNUSABLE_PREFIX + _slug(name)
    existing = {
        row.lower()
        for row in (
            await db.execute(select(User.username).where(User.username.ilike(base + "%")))
        ).scalars()
    }
    if base.lower() not in existing:
        return base
    index = 2
    while f"{base}-{index}".lower() in existing:
        index += 1
    return f"{base}-{index}"


async def create_api_key(
    db: AsyncSession,
    *,
    name: str,
    role: str,
    created_by: str,
    expires_at: datetime | None = None,
) -> tuple[ApiKey, str]:
    """Create the machine user + key row; return the row and the plaintext secret (shown once)."""
    if role not in ROLES:
        raise ValueError(f"unknown role: {role}")
    username = await _machine_username(db, name)
    user = User(
        username=username,
        email=None,
        password_hash=MACHINE_USER_PASSWORD_HASH,
        role=role,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    await db.flush()
    secret, prefix = generate_api_key()
    row = ApiKey(
        name=name,
        key_hash=hash_api_key(secret),
        prefix=prefix,
        user_id=user.id,
        created_by=created_by,
        expires_at=expires_at,
    )
    db.add(row)
    await db.flush()
    return row, secret


async def resolve_api_key(db: AsyncSession, secret: str) -> User | None:
    """Resolve a presented secret to the active bound user, or None.

    Checks the hash, revocation and expiry; refreshes ``last_used_at`` best-effort (a lost
    bookkeeping write must never fail a request).
    """
    if not secret.startswith("sia_"):
        return None
    row = (
        await db.execute(select(ApiKey).where(ApiKey.key_hash == hash_api_key(secret)))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        return None
    if row.expires_at is not None and row.expires_at < utcnow():
        return None
    user = await db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    try:
        row.last_used_at = utcnow()
        await db.flush()
    except Exception:  # noqa: BLE001 - bookkeeping only
        pass
    return user


async def revoke_api_key(db: AsyncSession, row: ApiKey, revoked_by: str) -> None:
    """Revoke a key and deactivate the machine user (existing sessions still expire naturally)."""
    row.revoked_at = utcnow()
    row.revoked_by = revoked_by
    user = await db.get(User, row.user_id)
    if user is not None:
        user.is_active = False
    await db.flush()
