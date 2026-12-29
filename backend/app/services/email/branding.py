"""Optional email branding (Phase K): read/write the singleton.

The branding is rendered by ``templates.py`` via a plain ``branding`` dict injected into the
render context by ``notify()`` — the templates degrade to today's look when it is absent/empty.
The logo is an ``<img>`` the recipient's mail client fetches; the server never requests it, so
``logo_url`` validation is scheme/header-injection only, not an SSRF fetch.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailBranding


async def load_branding(db: AsyncSession) -> dict[str, str] | None:
    """The branding singleton as a plain dict, or ``None`` when empty/absent."""
    row = await db.get(EmailBranding, 1)
    if row is None:
        return None
    out: dict[str, str] = {}
    if row.brand_color:
        out["brand_color"] = row.brand_color
    if row.logo_url:
        out["logo_url"] = row.logo_url
    if row.logo_alt:
        out["logo_alt"] = row.logo_alt
    if row.signature:
        out["signature"] = row.signature
    return out or None


async def apply_branding(db: AsyncSession, payload: dict[str, Any], actor: str) -> EmailBranding:
    """Upsert the singleton from a validated payload (all fields optional)."""
    row = await db.get(EmailBranding, 1)
    if row is None:
        row = EmailBranding(id=1)
        db.add(row)
    row.brand_color = payload.get("brand_color")
    row.logo_url = payload.get("logo_url")
    row.logo_alt = payload.get("logo_alt")
    row.signature = payload.get("signature")
    row.updated_by = actor
    await db.flush()
    return row
