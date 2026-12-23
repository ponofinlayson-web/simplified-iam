"""Security primitives: password hashing, session tokens, lockout helpers."""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import UTC, datetime, timedelta

import jwt
from passlib.context import CryptContext

from app.core.settings import get_settings

pwd_context = CryptContext(schemes=["bcrypt"], bcrypt__rounds=12, deprecated="auto")

_LOCKOUTS: dict[str, list[float]] = {}
_MAX_TRACKED_ATTEMPTS = 50


def hash_password(password: str) -> str:
    """Hash a password with bcrypt (cost 12)."""
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password against its bcrypt hash in constant time."""
    try:
        return pwd_context.verify(password, password_hash)
    except Exception:  # malformed hash
        return False


def _attempts_key(username: str, ip: str) -> str:
    return f"{username.lower()}|{ip}"


def _prune(attempts: list[float], window_seconds: int) -> list[float]:
    cutoff = time.monotonic() - window_seconds
    return [t for t in attempts if t > cutoff]


def record_failed_login(username: str, ip: str) -> None:
    """Record a failed login attempt for lockout tracking."""
    settings = get_settings()
    key = _attempts_key(username, ip)
    attempts = _prune(_LOCKOUTS.get(key, []), settings.lockout_duration_minutes * 60)
    attempts.append(time.monotonic())
    _LOCKOUTS[key] = attempts[-_MAX_TRACKED_ATTEMPTS:]


def clear_failed_logins(username: str, ip: str) -> None:
    """Clear lockout state after a successful login."""
    _LOCKOUTS.pop(_attempts_key(username, ip), None)


def is_locked_out(username: str, ip: str) -> bool:
    """Return True when the account/IP pair exceeded the failed-attempt limit."""
    settings = get_settings()
    key = _attempts_key(username, ip)
    attempts = _prune(_LOCKOUTS.get(key, []), settings.lockout_duration_minutes * 60)
    if attempts:
        _LOCKOUTS[key] = attempts
    else:
        _LOCKOUTS.pop(key, None)
    return len(attempts) >= settings.max_login_attempts


def failed_attempt_count(username: str, ip: str) -> int:
    """Return the current failed-attempt count within the lockout window."""
    settings = get_settings()
    attempts = _prune(
        _LOCKOUTS.get(_attempts_key(username, ip), []), settings.lockout_duration_minutes * 60
    )
    return len(attempts)


def create_session_token(
    *,
    user_id: int,
    username: str,
    role: str,
    lifetime_minutes: int | None = None,
    secret: str | None = None,
) -> str:
    """Issue a signed JWT session token."""
    settings = get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=lifetime_minutes or settings.session_lifetime_minutes)
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": hashlib.sha1(f"{user_id}:{now.timestamp()}".encode()).hexdigest(),  # noqa: S324
    }
    return jwt.encode(payload, secret or settings.secret_key, algorithm="HS256")


def decode_session_token(token: str, secret: str | None = None) -> dict | None:
    """Decode and validate a session token; return claims or None."""
    try:
        return jwt.decode(
            token,
            secret or get_settings().secret_key,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None


def constant_time_eq(a: str, b: str) -> bool:
    """Compare two strings in constant time."""
    return hmac.compare_digest(a.encode(), b.encode())
