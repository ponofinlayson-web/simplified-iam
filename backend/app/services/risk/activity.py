"""Parse the last-activity value a connector persisted for an account.

``auto`` (the default for file, LDAP, Web API and SCIM sources) tries, in order: ISO 8601
(with or without a timezone, ``T`` or space, fractional seconds), ``YYYY-MM-DD``, a Windows
FILETIME (an 18-digit integer, 100 ns ticks since 1601-01-01 — what Active Directory stores in
``lastLogonTimestamp`` / ``lastLogoff``) and Unix seconds. A value the format cannot make sense
of is *unknown*, never "now": an unreadable timestamp must not make an account look active.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

FILETIME_EPOCH = datetime(1601, 1, 1)
# 100 ns intervals in one second; FILETIME values are 18 digits (>= 10^17) in practice.
FILETIME_MIN = 10**17
UNIX_MAX = 10**11  # a Unix-seconds value below this is a date before year 5138 — a sane bound

FORMATS = ("auto", "iso8601", "date", "filetime", "unix_seconds")


def _naive_utc(value: datetime) -> datetime:
    """Strip to a naive UTC datetime (the database stores naive UTC throughout)."""
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


def _parse_iso(value: str) -> datetime | None:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _naive_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


def _parse_date(value: str) -> datetime | None:
    text = value.strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None


def _parse_filetime(value: Any) -> datetime | None:
    try:
        ticks = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    if ticks < FILETIME_MIN or ticks > 10**19:
        return None
    return FILETIME_EPOCH + timedelta(microseconds=ticks // 10)


def _parse_unix(value: Any) -> datetime | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if number < 0 or number > UNIX_MAX:
        return None
    return _naive_utc(datetime.fromtimestamp(number, tz=UTC))


def parse_activity(value: Any, fmt: str = "auto") -> datetime | None:
    """The instant a raw last-activity value means, or ``None`` when it is unknown."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return _naive_utc(value)
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "never", "-"):
        return None
    if fmt == "iso8601":
        return _parse_iso(text)
    if fmt == "date":
        return _parse_date(text)
    if fmt == "filetime":
        return _parse_filetime(text)
    if fmt == "unix_seconds":
        return _parse_unix(text)
    # auto: the integer shapes first (a FILETIME is never a valid ISO date), then dates.
    if text.isdigit():
        parsed = _parse_filetime(text) or _parse_unix(text)
        if parsed is not None:
            return parsed
    parsed = _parse_iso(text)
    if parsed is not None:
        return parsed
    return _parse_date(text)


def days_since(stamp: datetime | None, *, now: datetime) -> int | None:
    """Whole days between ``stamp`` and ``now``; ``None`` when ``stamp`` is unknown."""
    if stamp is None:
        return None
    delta = now - _naive_utc(stamp)
    return max(0, delta.days)
