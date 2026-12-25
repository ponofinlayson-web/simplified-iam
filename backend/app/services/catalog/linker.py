"""Catalog linker: decide which catalog role an entitlement refers to.

Three rules, in order, per entitlement:

1. ``attributes.catalog_key`` — the connector told us (highest confidence).
2. Connector-type vendor preference + normalised exact name (Entra sources → Entra catalog).
3. Admin-defined naming patterns per connector type; the capture group is the role name.

Rules 1 and 2 are auto-links (confidence 1.0). Patterns are suggestions only (confidence 0.6).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import CatalogRole, CatalogSettings, EntitlementCatalogLink
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.schemas.catalog import effective_privileged
from app.services.catalog.loader import ensure_seeded
from app.services.catalog.queries import active_role_clause

CONNECTOR_VENDOR = {
    "entra": "microsoft-entra-id",
    "ldap": None,
    "delimited_file": None,
    "web_api": None,
}

PATTERN_CONFIDENCE = 0.6
EXACT_CONFIDENCE = 1.0


def normalise(name: str) -> str:
    """Case- and whitespace-insensitive comparison key for role names."""
    text = unicodedata.normalize("NFKC", str(name or "")).strip().lower()
    return re.sub(r"[\s_]+", "-", text)


async def get_settings(db: AsyncSession) -> CatalogSettings:
    """Load the catalog settings singleton, creating it on first use."""
    settings = await db.get(CatalogSettings, 1)
    if settings is None:
        settings = CatalogSettings(id=1)
        db.add(settings)
        await db.flush()
    return settings


@dataclass
class Candidate:
    """One link candidate with its confidence and why."""

    role: CatalogRole
    confidence: float
    method: str
    reason: str


async def _role_index(
    db: AsyncSession, vendor_code: str | None = None
) -> dict[tuple[str, str], CatalogRole]:
    """Index active roles by ``(vendor_code, normalised name)``.

    Retired roles and roles of disabled vendors are skipped: a disabled vendor is not part of
    the environment, so neither exact-name matching nor patterns may reach its roles.
    """
    query = select(CatalogRole).where(active_role_clause())
    if vendor_code:
        query = query.where(CatalogRole.vendor_code == vendor_code)
    rows = (await db.execute(query)).scalars().all()
    return {(row.vendor_code, normalise(row.name)): row for row in rows}


async def _by_key(db: AsyncSession, key: str) -> CatalogRole | None:
    """Look a role up by ``vendor/key`` or by a bare key across every enabled vendor."""
    text = str(key or "").strip()
    if not text:
        return None
    if "/" in text:
        vendor_code, _, role_key = text.partition("/")
        return await db.scalar(
            select(CatalogRole).where(
                CatalogRole.vendor_code == vendor_code,
                CatalogRole.key == role_key,
                active_role_clause(),
            )
        )
    return await db.scalar(
        select(CatalogRole)
        .where(CatalogRole.key == text, active_role_clause())
        .order_by(CatalogRole.vendor_code)
        .limit(1)
    )


async def candidates_for(
    db: AsyncSession,
    entitlement: Entitlement,
    source: DataSource | None,
    *,
    include_patterns: bool = True,
    vendor_code: str | None = None,
) -> list[Candidate]:
    """Ranked candidates for one entitlement (best first).

    ``vendor_code`` restricts the search to one vendor's roles (used when a vendor is enabled,
    so its roles link immediately without touching other vendors' entitlements).
    """
    await ensure_seeded(db)
    settings = await get_settings(db)
    out: list[Candidate] = []
    seen: set[int] = set()

    catalog_key = str((entitlement.attributes or {}).get("catalog_key") or "").strip()
    if catalog_key:
        role = await _by_key(db, catalog_key)
        if role is not None and (vendor_code is None or role.vendor_code == vendor_code):
            out.append(
                Candidate(
                    role=role,
                    confidence=EXACT_CONFIDENCE,
                    method="catalog_key",
                    reason=f"Connector provided the catalog key {catalog_key}",
                )
            )
            seen.add(role.id)

    vendor_for_source = _vendor_for(source)
    if vendor_for_source and (vendor_code is None or vendor_for_source == vendor_code):
        index = await _role_index(db, vendor_for_source)
        role = index.get((vendor_for_source, normalise(entitlement.name)))
        if role is None and entitlement.display_name:
            role = index.get((vendor_for_source, normalise(entitlement.display_name)))
        if role is not None and role.id not in seen:
            out.append(
                Candidate(
                    role=role,
                    confidence=EXACT_CONFIDENCE,
                    method="exact_name",
                    reason=f"Name matches the {role.vendor_code} role exactly",
                )
            )
            seen.add(role.id)

    if include_patterns:
        for candidate in await _pattern_candidates(
            db, entitlement, source, settings, vendor_code=vendor_code
        ):
            if candidate.role.id not in seen:
                out.append(candidate)
                seen.add(candidate.role.id)
    out.sort(key=lambda item: (-item.confidence, item.role.name))
    return out


def _vendor_for(source: DataSource | None) -> str | None:
    if source is None:
        return None
    return CONNECTOR_VENDOR.get(source.source_type)


def compile_pattern(pattern: str) -> re.Pattern[str] | None:
    """Compile an admin naming pattern case-insensitively.

    The documented example is ``^(?i)(?:AAD|Entra)[-_ .](.+)$``. Python's ``re`` rejects a
    global flag that is not at position 0, so a leading ``(?i)`` anywhere is stripped and the
    flag applied explicitly; the pattern keeps working whichever way the admin wrote it.
    """
    cleaned = str(pattern).replace("(?i)", "").strip()
    if not cleaned:
        return None
    try:
        return re.compile(cleaned, re.IGNORECASE | re.UNICODE)
    except re.error:
        return None


async def _pattern_candidates(
    db: AsyncSession,
    entitlement: Entitlement,
    source: DataSource | None,
    settings: CatalogSettings,
    *,
    vendor_code: str | None = None,
) -> list[Candidate]:
    """Apply the admin naming patterns for the entitlement's connector type."""
    if source is None:
        return []
    patterns = (settings.naming_patterns or {}).get(source.source_type) or []
    if not patterns:
        return []
    index = await _role_index(db, vendor_code)
    out: list[Candidate] = []
    for pattern in patterns:
        compiled = compile_pattern(str(pattern))
        if compiled is None:
            continue
        match = compiled.search(entitlement.name)
        if not match or not match.groups():
            continue
        role_name = normalise(match.group(1))
        for (_vendor_code, name), role in index.items():
            if name != role_name:
                continue
            out.append(
                Candidate(
                    role=role,
                    confidence=PATTERN_CONFIDENCE,
                    method="pattern",
                    reason=f"Name matches the {source.source_type} pattern {pattern}",
                )
            )
            break
    return out


async def apply_auto_links(
    db: AsyncSession,
    *,
    source: DataSource | None = None,
    dry_run: bool = False,
    actor: str = "system",
    audit: bool = True,
    sync_privileged: bool = True,
    vendor_code: str | None = None,
) -> dict[str, int]:
    """Link every entitlement of a source (or all) whose candidate is an auto-link.

    Pattern suggestions are *not* applied here; they are recorded as pending suggestions
    (``dismissed = False`` is reserved for real links, so a suggestion is stored as a link
    with ``link_method='pattern'`` and no privilege effect until it is accepted).
    ``vendor_code`` narrows the candidates to one vendor's roles (vendor enablement).
    """
    from app.services.catalog.effects import link_entitlement
    from app.services.catalog.suggestions import record_suggestion

    await ensure_seeded(db)
    settings = await get_settings(db)
    query = select(Entitlement)
    if source is not None:
        query = query.where(Entitlement.source_id == source.id)
    entitlements = (await db.execute(query)).scalars().all()
    sources = {row.id: row for row in (await db.execute(select(DataSource))).scalars().all()}
    linked = 0
    flagged = 0
    suggested = 0
    for entitlement in entitlements:
        candidates = await candidates_for(
            db, entitlement, sources.get(entitlement.source_id), vendor_code=vendor_code
        )
        existing = await db.get(EntitlementCatalogLink, entitlement.id)
        if existing is not None:
            # Any stored row is a decision: a real link stays, a dismissed suggestion stays
            # dismissed so it never comes back.
            continue
        auto = next(
            (item for item in candidates if item.method in ("catalog_key", "exact_name")), None
        )
        if auto is not None and not settings.auto_link_enabled:
            # Auto-linking switched off: nothing is written (the suggest endpoint still shows it).
            continue
        if auto is not None:
            if sync_privileged and effective_privileged(auto.role):
                flagged += 1
            if dry_run:
                linked += 1
                continue
            await link_entitlement(
                db,
                entitlement,
                auto.role,
                method=auto.method,
                confidence=auto.confidence,
                actor=actor,
                audit=audit,
                sync_privileged=sync_privileged,
            )
            linked += 1
            continue
        suggestion = next((item for item in candidates if item.method == "pattern"), None)
        if suggestion is not None:
            if dry_run:
                suggested += 1
                continue
            await record_suggestion(
                db, entitlement, suggestion.role, confidence=suggestion.confidence, actor=actor
            )
            suggested += 1
    if not dry_run:
        await db.flush()
    return {"linked": linked, "flagged": flagged, "suggested": suggested}


__all__ = [
    "EXACT_CONFIDENCE",
    "PATTERN_CONFIDENCE",
    "Candidate",
    "apply_auto_links",
    "candidates_for",
    "get_settings",
    "normalise",
]
