"""Catalog loader: validate the shipped files and upsert them idempotently.

The loader is the only writer of shipped data. It never deletes a role that an entitlement is
linked to; a role that disappeared from the files is marked ``retired_at`` instead.

The core is written against the *sync* ORM ``Session`` so that two very different callers run
the very same code: the application (through ``AsyncSession.run_sync``) and Alembic migration
0006 (through ``Session(bind=op.get_bind())``). That keeps "the migration seeds through the
same idempotent loader the app uses" literally true instead of a copy.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models.catalog import (
    CatalogMeta,
    CatalogRole,
    CatalogSettings,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.mixins import utcnow
from app.schemas.catalog import CatalogRoleData, CatalogVendorData
from app.services.catalog.privilege import detail_for, sensitive_actions

logger = logging.getLogger("simplified-iam.catalog")

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "role_catalog"
EXCLUDED_FILES = frozenset({"sensitive-actions.json"})
CATALOG_VERSION = "2026.12.25-1"


def vendor_files(data_dir: Path = DATA_DIR) -> list[Path]:
    """Every shipped vendor file, sorted by name (adding a vendor is adding a file)."""
    return sorted(
        path
        for path in data_dir.glob("*.json")
        if path.is_file() and path.name not in EXCLUDED_FILES
    )


@dataclass
class LoadResult:
    """What one loader run changed."""

    created: int = 0
    updated: int = 0
    retired: int = 0
    unchanged: int = 0
    role_count: int = 0
    vendors: dict[str, int] = field(default_factory=dict)


def read_vendor_file(path: Path) -> CatalogVendorData:
    """Read, parse and validate one vendor file."""
    return CatalogVendorData.model_validate(json.loads(path.read_text(encoding="utf-8")))


def load_vendor_documents(data_dir: Path = DATA_DIR) -> list[CatalogVendorData]:
    """Every shipped vendor document, validated."""
    return [read_vendor_file(path) for path in vendor_files(data_dir)]


def catalog_version() -> str:
    """The catalog build version."""
    return CATALOG_VERSION


def _normalise(value: Any) -> Any:
    """Round-trip through JSON so stored values compare equal to freshly parsed ones."""
    return json.loads(json.dumps(value, default=str))


def _row_changed(row: CatalogRole, payload: dict[str, Any]) -> bool:
    """True when any shipped field differs from the stored row."""
    for field_name, value in payload.items():
        current = getattr(row, field_name)
        if field_name in ("attributes", "actions"):
            if _normalise(current) != value:
                return True
        elif current != value:
            return True
    return False


def flag_for(role_data: CatalogRoleData) -> tuple[bool, str | None, str | None]:
    """Resolve ``(privileged, basis, detail)`` for a shipped role.

    A file may carry ``privileged: null`` (Entra) and let the rule set decide; a curated or
    vendor-marked file carries the decision and its evidence already.
    """
    if role_data.privileged is not None:
        return bool(role_data.privileged), role_data.privileged_basis, role_data.privileged_detail
    matched = sensitive_actions(role_data.actions)
    if not matched:
        return False, None, None
    detail = detail_for(role_data.actions)
    if (role_data.attributes or {}).get("vendor_marked_privileged"):
        detail = f"Vendor labels this role privileged. {detail}"
    return True, "sensitive_action", detail


def load_catalog_sync(session: Session, *, actor: str = "system") -> LoadResult:
    """Validate and upsert every shipped vendor file on a sync session. Idempotent."""
    result = LoadResult()
    now = utcnow()
    seen_keys: set[tuple[str, str]] = set()

    for document in load_vendor_documents():
        vendor = session.get(CatalogVendor, document.code)
        if vendor is None:
            vendor = CatalogVendor(code=document.code)
            session.add(vendor)
        vendor.vendor = document.vendor
        vendor.product = document.product
        vendor.docs_url = document.docs_url
        vendor.description_license = document.description_license
        vendor.license_note = document.license_note
        vendor.reviewed_at = document.reviewed_at
        if vendor.enabled is None:
            # First sight only: a tenant's enable/disable choice survives every reload.
            vendor.enabled = document.enabled_by_default

        for role_data in document.roles:
            seen_keys.add((document.code, role_data.key))
            privileged, basis, detail = flag_for(role_data)
            payload = {
                "name": role_data.name,
                "description": role_data.description,
                "summary": role_data.summary,
                "category": role_data.category,
                "tier": role_data.tier,
                "privileged": privileged,
                "privileged_basis": basis,
                "privileged_detail": detail,
                "rationale": role_data.rationale,
                "is_default": role_data.is_default,
                "source_url": role_data.source_url,
                "attributes": _normalise(role_data.attributes),
                "actions": _normalise(role_data.actions),
                "retired_at": None,
            }
            row = session.scalar(
                select(CatalogRole).where(
                    CatalogRole.vendor_code == document.code, CatalogRole.key == role_data.key
                )
            )
            if row is None:
                row = CatalogRole(vendor_code=document.code, key=role_data.key)
                session.add(row)
                result.created += 1
            elif _row_changed(row, payload):
                result.updated += 1
            else:
                result.unchanged += 1
            for field_name, value in payload.items():
                setattr(row, field_name, value)
        session.flush()
        result.vendors[document.code] = len(document.roles)

    _mark_retired(session, seen_keys, now, result)
    _refresh_vendor_counts(session)
    if session.get(CatalogSettings, 1) is None:
        # Settings singleton (also on databases created with create_all; the migration seeds it).
        session.add(CatalogSettings(id=1))
    meta = session.get(CatalogMeta, 1)
    if meta is None:
        meta = CatalogMeta(id=1)
        session.add(meta)
    meta.version = catalog_version()
    meta.loaded_at = now
    # ``queries`` imports this module; the local import keeps the dependency one-directional.
    from app.services.catalog.queries import active_role_clause

    meta.role_count = int(
        session.scalar(select(func.count()).select_from(CatalogRole).where(active_role_clause()))
        or 0
    )
    result.role_count = meta.role_count
    session.flush()
    logger.info(
        "Catalog %s loaded: %s roles (%s new, %s updated, %s retired)",
        meta.version,
        meta.role_count,
        result.created,
        result.updated,
        result.retired,
    )
    return result


def _mark_retired(
    session: Session, seen_keys: set[tuple[str, str]], now: datetime, result: LoadResult
) -> None:
    """Retire roles that are gone from the files, unless an entitlement still links to them.

    Custom roles are not shipped, so they are never candidates; they belong to the tenant.
    """
    linked_role_ids = set(
        session.execute(
            select(EntitlementCatalogLink.catalog_role_id).where(
                EntitlementCatalogLink.dismissed.is_(False)
            )
        )
        .scalars()
        .all()
    )
    for row in (
        session.execute(select(CatalogRole).where(CatalogRole.origin == "native")).scalars().all()
    ):
        if (row.vendor_code, row.key) in seen_keys:
            continue
        if row.id in linked_role_ids:
            # A linked role is never deleted or retired; the link would dangle.
            result.unchanged += 1
        elif row.retired_at is None:
            row.retired_at = now
            result.retired += 1


def _refresh_vendor_counts(session: Session) -> None:
    """Recompute the per-vendor role and privileged counts."""
    rows = session.execute(
        select(
            CatalogRole.vendor_code,
            func.count(CatalogRole.id),
            func.count(CatalogRole.id).filter(CatalogRole.privileged.is_(True)),
        ).group_by(CatalogRole.vendor_code)
    ).all()
    counts = {code: (int(total), int(privileged)) for code, total, privileged in rows}
    for vendor in session.execute(select(CatalogVendor)).scalars().all():
        total, privileged = counts.get(vendor.code, (0, 0))
        vendor.role_count = total
        vendor.privileged_count = privileged


async def load_catalog(db: AsyncSession, *, actor: str = "system") -> LoadResult:
    """Async entry point: run the sync loader on the session's underlying connection."""
    return await db.run_sync(load_catalog_sync, actor=actor)


async def ensure_seeded(db: AsyncSession) -> LoadResult | None:
    """Seed the catalog on first access (databases created with ``create_all``).

    Mirrors the lazy ``audit_chain_head`` seed: migration 0006 seeds explicitly, and this
    covers any database that has the tables but no rows. The seed commits itself because
    it runs inside read endpoints whose callers do not commit; otherwise every request would
    re-seed and roll back. Returns ``None`` when nothing was needed.
    """
    loaded = await db.scalar(select(func.count()).select_from(CatalogRole))
    if loaded:
        return None
    result = await load_catalog(db, actor="system")
    await db.commit()
    return result


async def reload_catalog(db: AsyncSession, *, actor: str = "system") -> LoadResult:
    """Re-run the loader and return a diff summary (the same code path as the seed)."""
    return await load_catalog(db, actor=actor)


__all__ = [
    "CATALOG_VERSION",
    "DATA_DIR",
    "EXCLUDED_FILES",
    "LoadResult",
    "catalog_version",
    "ensure_seeded",
    "flag_for",
    "load_catalog",
    "load_catalog_sync",
    "load_vendor_documents",
    "read_vendor_file",
    "reload_catalog",
    "vendor_files",
]
