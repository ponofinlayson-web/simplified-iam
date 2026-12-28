"""The five risk signals, the score and the cached identity columns.

Signals are computed from data already in the database; nothing is written back to any
source. One *active* row per (identity, signal) — a signal that no longer applies resolves
its row (history kept) and a signal that comes back is a **new** row (the brief: "recreate
when it reappears"; the partial unique index only constrains the active row).

Score = the sum of the active signal scores, capped at 100; level from the settings
thresholds (``medium`` / ``high``), ``low`` for any non-zero score below the medium threshold.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountEntitlement
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.risk import (
    DEFAULT_SERVICE_PATTERNS,
    DEFAULT_WEIGHTS,
    RISK_SEVERITIES,
    RiskSettings,
    RiskSignal,
)
from app.models.source import DataSource
from app.services.catalog.queries import effective_entitlement_privileged
from app.services.risk.activity import days_since, parse_activity
from app.services.sod.matching import effective_access

SIGNAL_LABELS = {
    "dormant_account": "Dormant account",
    "privileged_exposure": "Privileged exposure",
    "service_account_privileged": "Privileged service account",
    "service_account_dormant": "Dormant service account",
    "leaver_with_access": "Leaver with access",
}
SIGNAL_DESCRIPTIONS = {
    "dormant_account": "An active account with no sign-in for longer than the dormant threshold.",
    "privileged_exposure": "More privileged entitlements than the configured count.",
    "service_account_privileged": "A service account holding privileged access.",
    "service_account_dormant": "A service account with no sign-in for longer than the threshold.",
    "leaver_with_access": "A lifecycle state that is not active while access is still held.",
}

# ``leave`` is employed-on-leave (precedence.lifecycle_from_status) — never a leaver.
LEAVER_STATES = ("inactive", "terminated")
LEVEL_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}
PRIVILEGED_EXPOSURE_CAP = 40


@dataclass
class Signal:
    signal: str
    severity: str
    score: int
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class IdentityRisk:
    identity_id: int
    signals: list[Signal] = field(default_factory=list)
    score: int = 0
    level: str = "none"


@dataclass
class RiskOutcome:
    evaluated: int = 0
    opened: int = 0
    updated: int = 0
    resolved: int = 0
    identities: list[IdentityRisk] = field(default_factory=list)


def level_for_score(score: int, settings: RiskSettings) -> str:
    if score >= settings.high_threshold:
        return "high"
    if score >= settings.medium_threshold:
        return "medium"
    if score > 0:
        return "low"
    return "none"


def score_for_signals(signals: list[Signal]) -> int:
    return min(100, sum(item.score for item in signals))


async def get_settings(db: AsyncSession) -> RiskSettings:
    """The singleton row, created with defaults when missing."""
    row = (await db.execute(select(RiskSettings).where(RiskSettings.id == 1))).scalars().first()
    if row is None:
        row = RiskSettings(
            id=1,
            dormant_after_days=90,
            privileged_count_threshold=5,
            service_account_patterns=list(DEFAULT_SERVICE_PATTERNS),
            weights=dict(DEFAULT_WEIGHTS),
            medium_threshold=25,
            high_threshold=50,
            enabled={key: True for key in DEFAULT_WEIGHTS},
        )
        db.add(row)
        await db.flush()
    return row


async def privileged_entitlement_ids(db: AsyncSession, candidates: set[int]) -> set[int]:
    """Which of ``candidates`` are privileged (catalog-aware: a dormant link does not count)."""
    if not candidates:
        return set()
    rows = await db.execute(
        select(Entitlement.id).where(
            Entitlement.id.in_(list(candidates)),
            effective_entitlement_privileged(),
        )
    )
    return {int(row[0]) for row in rows.all()}


def account_type_for(identity: Identity, patterns: list[str], account_names: list[str]) -> str:
    """``service`` / ``person`` from the manual flag (wins) or the name patterns (auto).

    ``account_type`` is a manual flag: ``service`` forces service, ``person`` forces person,
    and ``None`` (the default) is auto — the configured patterns decide.
    """
    if identity.account_type == "service":
        return "service"
    if identity.account_type == "person":
        return "person"
    compiled = []
    for raw in patterns:
        try:
            compiled.append(re.compile(raw, re.IGNORECASE))
        except re.error:
            continue
    haystacks = [(identity.username or "").lower(), *(name.lower() for name in account_names)]
    if any(haystack and pattern.search(haystack) for pattern in compiled for haystack in haystacks):
        return "service"
    return "person"


def matched_service_pattern(
    identity: Identity, patterns: list[str], account_names: list[str]
) -> str | None:
    """The first configured pattern that matches, for the signal's ``details``."""
    haystacks = [(identity.username or "").lower(), *(name.lower() for name in account_names)]
    for raw in patterns:
        try:
            pattern = re.compile(raw, re.IGNORECASE)
        except re.error:
            continue
        if any(haystack and pattern.search(haystack) for haystack in haystacks):
            return raw
    return None


async def source_activity_configs(db: AsyncSession) -> dict[int, dict[str, Any]]:
    """``{source_id: {activity_attribute, activity_format}}`` for every source with activity data.

    An unset attribute means the source carries no activity data and its accounts are *unknown*
    (never dormant) — LDAP never sets one by default and the file connector only when the
    administrator names the column.
    """
    rows = await db.execute(select(DataSource.id, DataSource.connector_config))
    out: dict[int, dict[str, Any]] = {}
    for source_id, config in rows.all():
        config = config or {}
        if config.get("activity_attribute"):
            out[int(source_id)] = {
                "activity_attribute": config["activity_attribute"],
                "activity_format": config.get("activity_format") or "auto",
            }
    return out


def _account_activity(account, configs: dict[int, dict[str, Any]], now: datetime) -> dict[str, Any]:
    """One account's activity read: ``{last_activity, days, known}`` (unknown when unreadable)."""
    config = configs.get(int(account.source_id))
    if not config:
        return {"known": False}
    raw = (account.attributes or {}).get(config["activity_attribute"])
    stamp = parse_activity(raw, config["activity_format"])
    if stamp is None:
        return {"known": False}
    return {
        "known": True,
        "last_activity": stamp.replace(microsecond=0).isoformat(),
        "days": days_since(stamp, now=now),
    }


async def evaluate_identity(
    db: AsyncSession,
    identity: Identity,
    *,
    settings: RiskSettings,
    now: datetime,
    access: dict[int, set[int]] | None = None,
    privileged: set[int] | None = None,
    configs: dict[int, dict[str, Any]] | None = None,
) -> IdentityRisk:
    """Compute the signals for one identity (no writes) — the rules in the brief's table."""
    if access is None:
        access = await effective_access(db, {identity.id})
    held = set(access.get(identity.id, set()))
    if privileged is None:
        privileged = await privileged_entitlement_ids(db, held)
    held_privileged = held & privileged
    enabled = (
        settings.enabled if settings.enabled is not None else {k: True for k in DEFAULT_WEIGHTS}
    )
    weights = {**DEFAULT_WEIGHTS, **(settings.weights or {})}
    if configs is None:
        configs = await source_activity_configs(db)
    signals: list[Signal] = []
    # Query accounts explicitly: ``identity.accounts`` is a view-only selectin relationship that
    # is not populated when the caller hands us a transient identity (and lazy-loading it inside
    # the event loop raises MissingGreenlet).
    accounts = list(
        (await db.execute(select(Account).where(Account.identity_id == identity.id)))
        .scalars()
        .all()
    )
    account_names = [
        name
        for name in (account.account_name or account.display_name for account in accounts)
        if name
    ]
    patterns = settings.service_account_patterns or []
    account_type = account_type_for(identity, patterns, account_names)
    matched_pattern = (
        matched_service_pattern(identity, patterns, account_names)
        if account_type == "service" and identity.account_type != "service"
        else None
    )

    activity = [_account_activity(account, configs, now) for account in accounts]
    threshold = settings.dormant_after_days
    # Only *active* accounts can be dormant; disabled ones are not dormant.
    dormant_rows: list[tuple[Any, dict[str, Any]]] = []
    for account, info in zip(accounts, activity, strict=True):
        if account.is_active and info.get("known") and info["days"] > threshold:
            dormant_rows.append((account, info))
    # Which entitlements are held through which (active) account: for the privileged-dormant
    # rule, a dormant account "holds a privileged entitlement" when any of its entitlements is
    # privileged. Loaded once per identity below (one query).
    dormant_privileged = False
    if dormant_rows and held_privileged:
        rows = await db.execute(
            select(AccountEntitlement.account_id, AccountEntitlement.entitlement_id).where(
                AccountEntitlement.account_id.in_(account.id for account, _ in dormant_rows)
            )
        )
        by_account: dict[int, set[int]] = {}
        for account_id, entitlement_id in rows.all():
            by_account.setdefault(int(account_id), set()).add(int(entitlement_id))
        for account, _ in dormant_rows:
            if by_account.get(account.id, set()) & held_privileged:
                dormant_privileged = True
                break
    all_known = [info for info in activity if info.get("known")]
    every_unknown = not all_known
    dormant = bool(dormant_rows)

    if (
        enabled.get("dormant_account")
        and account_type == "person"
        and dormant
        and not every_unknown
    ):
        details = {
            "accounts": [
                {
                    "account_id": account.id,
                    "account_name": account.account_name or account.native_id,
                    "source_id": account.source_id,
                    "last_activity": info["last_activity"],
                    "days": info["days"],
                    "privileged": dormant_privileged,
                }
                for account, info in dormant_rows
            ],
            "threshold_days": threshold,
        }
        signals.append(
            Signal(
                "dormant_account",
                "high" if dormant_privileged else "medium",
                int(weights["dormant_account"]) + (10 if dormant_privileged else 0),
                details,
            )
        )
    threshold_count = max(1, settings.privileged_count_threshold)
    if enabled.get("privileged_exposure") and len(held_privileged) >= threshold_count:
        over = len(held_privileged) - threshold_count
        names = await entitlement_names(db, held_privileged)
        signals.append(
            Signal(
                "privileged_exposure",
                "high" if len(held_privileged) >= 2 * threshold_count else "medium",
                min(PRIVILEGED_EXPOSURE_CAP, int(weights["privileged_exposure"]) + 5 * over),
                {
                    "count": len(held_privileged),
                    "threshold": threshold_count,
                    "over": over,
                    "entitlements": [
                        {"id": entitlement_id, "name": names.get(entitlement_id, "")}
                        for entitlement_id in sorted(held_privileged)
                    ],
                },
            )
        )
    if account_type == "service":
        service_details = {"pattern": matched_pattern} if matched_pattern else {"manual_flag": True}
        if enabled.get("service_account_privileged") and held_privileged:
            names = await entitlement_names(db, held_privileged)
            signals.append(
                Signal(
                    "service_account_privileged",
                    "high",
                    int(weights["service_account_privileged"]),
                    {
                        **service_details,
                        "privileged_count": len(held_privileged),
                        "entitlements": [
                            {"id": entitlement_id, "name": names.get(entitlement_id, "")}
                            for entitlement_id in sorted(held_privileged)
                        ],
                    },
                )
            )
        if enabled.get("service_account_dormant") and dormant:
            signals.append(
                Signal(
                    "service_account_dormant",
                    "medium",
                    int(weights["service_account_dormant"]),
                    {
                        **service_details,
                        "accounts": len(dormant_rows),
                        "days": max(info["days"] for _, info in dormant_rows),
                        "threshold_days": threshold,
                    },
                )
            )
    if enabled.get("leaver_with_access") and held:
        # ``leave`` is employed-on-leave (precedence.lifecycle_from_status) — never a leaver.
        leaver = identity.lifecycle_state in LEAVER_STATES or not identity.is_active
        if leaver:
            signals.append(
                Signal(
                    "leaver_with_access",
                    "high",
                    int(weights["leaver_with_access"]),
                    {
                        "lifecycle_state": identity.lifecycle_state,
                        "is_active": identity.is_active,
                        "entitlements": len(held),
                    },
                )
            )
    return IdentityRisk(identity_id=identity.id, signals=signals)


async def entitlement_names(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Entitlement.id, Entitlement.name).where(Entitlement.id.in_(list(ids)))
    )
    return {int(row.id): row.name for row in rows.all()}


async def evaluate(
    db: AsyncSession,
    *,
    identity_ids: set[int] | None = None,
    now: datetime | None = None,
    commit: bool = False,
) -> RiskOutcome:
    """Recompute the signals and the cached ``risk_*`` identity columns.

    ``identity_ids=None`` recomputes every identity (the sync-end hook); a set recomputes only
    those (the identity-update hook). Commits only when ``commit`` is True.
    """
    from app.models.mixins import utcnow

    stamp = now or utcnow()
    settings = await get_settings(db)
    outcome = RiskOutcome()
    query = select(Identity)
    if identity_ids is not None:
        if not identity_ids:
            return outcome
        query = query.where(Identity.id.in_(list(identity_ids)))
    identities = (await db.execute(query)).scalars().all()
    if not identities:
        return outcome
    all_ids = {int(identity.id) for identity in identities}
    access = await effective_access(db, all_ids)
    candidates: set[int] = set()
    for ids in access.values():
        candidates |= ids
    privileged = await privileged_entitlement_ids(db, candidates)
    configs = await source_activity_configs(db)
    active_rows = await db.execute(
        select(RiskSignal).where(
            RiskSignal.identity_id.in_(list(all_ids)),
            RiskSignal.resolved_at.is_(None),
        )
    )
    existing: dict[tuple[int, str], RiskSignal] = {}
    for row in active_rows.scalars().all():
        existing[(int(row.identity_id), row.signal)] = row

    for identity in identities:
        risk = await evaluate_identity(
            db,
            identity,
            settings=settings,
            now=stamp,
            access=access,
            privileged=privileged,
            configs=configs,
        )
        risk.score = score_for_signals(risk.signals)
        risk.level = level_for_score(risk.score, settings)
        outcome.identities.append(risk)
        outcome.evaluated += 1
        seen: set[str] = set()
        for signal in risk.signals:
            seen.add(signal.signal)
            row = existing.get((identity.id, signal.signal))
            payload = {
                "severity": signal.severity,
                "score": signal.score,
                "details": signal.details,
                "last_seen_at": stamp,
            }
            if row is None:
                # A signal that reappears is a *new* row (the resolved one is history); the
                # partial unique index only constrains the active row.
                db.add(
                    RiskSignal(
                        identity_id=identity.id,
                        signal=signal.signal,
                        first_seen_at=stamp,
                        **payload,
                    )
                )
                outcome.opened += 1
            else:
                changed = (
                    row.severity != signal.severity
                    or row.score != signal.score
                    or row.details != signal.details
                )
                for key, value in payload.items():
                    setattr(row, key, value)
                if changed:
                    outcome.updated += 1
        for (row_identity_id, signal_name), row in existing.items():
            if row_identity_id != identity.id or signal_name in seen:
                continue
            row.resolved_at = stamp
            outcome.resolved += 1
        identity.risk_score = risk.score
        identity.risk_level = risk.level
        identity.risk_evaluated_at = stamp
    if commit:
        await db.commit()
    return outcome


async def summary_counts(db: AsyncSession) -> dict[str, Any]:
    """``{high, medium, low, by_signal}`` over the *active* signals and cached levels."""
    rows = await db.execute(select(Identity.risk_level).where(Identity.risk_level != "none"))
    levels = {"high": 0, "medium": 0, "low": 0}
    for (level,) in rows.all():
        if level in levels:
            levels[level] += 1
    active = await db.execute(select(RiskSignal.signal).where(RiskSignal.resolved_at.is_(None)))
    by_signal: dict[str, int] = {}
    for (signal_name,) in active.all():
        by_signal[signal_name] = by_signal.get(signal_name, 0) + 1
    return {**levels, "by_signal": by_signal}


__all__ = [
    "LEAVER_STATES",
    "LEVEL_ORDER",
    "PRIVILEGED_EXPOSURE_CAP",
    "RISK_SEVERITIES",
    "SIGNAL_DESCRIPTIONS",
    "SIGNAL_LABELS",
    "IdentityRisk",
    "RiskOutcome",
    "Signal",
    "account_type_for",
    "entitlement_names",
    "evaluate",
    "evaluate_identity",
    "get_settings",
    "level_for_score",
    "privileged_entitlement_ids",
    "score_for_signals",
    "source_activity_configs",
    "summary_counts",
]
