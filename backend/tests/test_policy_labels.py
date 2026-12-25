"""Every notification policy is listed under a friendly label, never its raw event key.

Found on the host in 0.8.1: the policies tab showed ``remediation_detected`` and
``remediation_still_present`` as raw keys because they had no ``EVENT_LABELS`` entry.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.models.notifications import POLICY_DEFAULTS, NotificationPolicy
from app.routers.policies import _label
from app.services.policies import EVENT_LABELS
from tests.conftest import login as _login

SEEDED_KEYS = [row[0] for row in POLICY_DEFAULTS]


def _policy(event_key: str) -> NotificationPolicy:
    return NotificationPolicy(
        event_key=event_key,
        enabled=True,
        repeat_every=1,
        repeat_unit="days",
        subject="s",
        intro_text="i",
    )


def test_every_seeded_event_has_a_friendly_label() -> None:
    assert len(SEEDED_KEYS) == len(set(SEEDED_KEYS))
    for key in SEEDED_KEYS:
        label = _label(_policy(key)).label
        assert label != key, key
        assert "_" not in label and " " in label, (key, label)
        assert label.strip() and label[0].isupper(), (key, label)


def test_every_event_key_literal_in_the_app_has_an_explicit_label() -> None:
    """An ``event_key="..."`` literal anywhere in ``app/`` names an event some service emits."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    emitted: set[str] = set()
    for path in app_dir.rglob("*.py"):
        emitted.update(re.findall(r'event_key\s*=\s*"([a-z_]+)"', path.read_text(encoding="utf-8")))
    assert emitted, "the scan finds no event keys - update the pattern"
    missing = sorted((emitted | set(SEEDED_KEYS)) - set(EVENT_LABELS))
    assert not missing, missing


@pytest.mark.asyncio
async def test_policies_endpoint_labels_every_seeded_row(client) -> None:  # noqa: ANN001
    """End to end: the rows the policies tab renders all carry a readable label."""
    await _login(client)
    response = await client.get("/api/notifications/policies")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["event_key"] for row in rows] == SEEDED_KEYS
    for row in rows:
        assert row["label"] != row["event_key"] and " " in row["label"], row
