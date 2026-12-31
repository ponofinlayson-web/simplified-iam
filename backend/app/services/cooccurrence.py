"""Co-occurrence suggestions: access profiles frequently assigned to the same identities."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.access_profile import AccessProfile, access_profile_identities


async def suggest_bundles(
    db: AsyncSession, *, min_shared: int = 2, limit: int = 10
) -> list[dict[str, Any]]:
    """Pairs of access profiles held by at least ``min_shared`` of the same identities.

    Descriptive only — this reads the current assignments and ranks co-occurring pairs by their
    shared-holder count; nothing is written.
    """
    rows = (
        await db.execute(
            select(
                access_profile_identities.c.access_profile_id,
                access_profile_identities.c.identity_id,
            )
        )
    ).all()
    holders: dict[int, set[int]] = {}
    for profile_id, identity_id in rows:
        holders.setdefault(profile_id, set()).add(identity_id)

    profile_ids = sorted(holders)
    names = {
        profile.id: profile.name
        for profile in (
            await db.execute(select(AccessProfile).where(AccessProfile.id.in_(profile_ids)))
        )
        .scalars()
        .all()
    }
    pairs: list[tuple[int, int, int]] = []
    for i in range(len(profile_ids)):
        for j in range(i + 1, len(profile_ids)):
            shared = holders[profile_ids[i]] & holders[profile_ids[j]]
            if len(shared) >= min_shared:
                pairs.append((len(shared), profile_ids[i], profile_ids[j]))
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))

    suggestions: list[dict[str, Any]] = []
    for shared, left, right in pairs[:limit]:
        left_name = names.get(left, f"profile {left}")
        right_name = names.get(right, f"profile {right}")
        suggestions.append(
            {
                "name": f"{left_name} + {right_name}",
                "access_profile_ids": [left, right],
                "profile_names": [left_name, right_name],
                "shared_holder_count": shared,
            }
        )
    return suggestions
