"""Reset a user's password directly in the database - no API call, no old password needed.

For the two situations a self-hosted admin actually runs into:

* the development instance forced a password change on first login, the new password is now
  unknown to the smoke-test scripts and screenshot runs (which expect ``admin`` / ``admin``);
* the admin password is simply lost.

Inside the running container::

    docker compose exec -e PYTHONPATH=/app app \\
        /app/.venv/bin/python -m app.reset_admin --password admin

``--username`` defaults to the bootstrap admin. The forced-change flag is **cleared** so the
next login is not interrupted; pass ``--must-change`` to keep it. From a checkout, run
``uv run python -m app.reset_admin`` to act on the local database instead.

To avoid the forced change on a development box altogether, set ``SIA_BOOTSTRAP_ADMIN_PASSWORD``
explicitly before the first start: an operator-supplied password is honoured as-is, only the
built-in ``admin`` / ``admin`` default is flagged for change.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.db as db_module
from app.core.security import hash_password
from app.core.settings import get_settings
from app.models.user import User


async def reset_password(
    db: AsyncSession, username: str, password: str, *, must_change: bool = False
) -> User | None:
    """Overwrite ``username``'s password hash and forced-change flag. ``None`` if no such user."""
    user = await db.scalar(select(User).where(User.username == username))
    if user is None:
        return None
    user.password_hash = hash_password(password)
    user.must_change_password = must_change
    await db.commit()
    return user


async def run(argv: list[str] | None = None) -> int:
    """CLI body (separate from :func:`main` so tests can drive it without ``asyncio.run``)."""
    parser = argparse.ArgumentParser(
        prog="python -m app.reset_admin", description="Reset a user's password in the database."
    )
    parser.add_argument("--username", default=get_settings().bootstrap_admin_username or "admin")
    parser.add_argument(
        "--password", required=True, help="new plain-text password (hashed before it is stored)"
    )
    parser.add_argument(
        "--must-change",
        action="store_true",
        help="keep the forced password change on the next login (default: clear it)",
    )
    args = parser.parse_args(argv)
    if not args.password:
        parser.error("--password must not be empty")
    async with db_module.SessionLocal() as db:
        user = await reset_password(db, args.username, args.password, must_change=args.must_change)
        if user is None:
            print(f"no user named {args.username!r}", file=sys.stderr)
            return 1
        print(
            f"password reset for {user.username!r} (role={user.role}); "
            f"must_change_password={user.must_change_password}"
        )
        return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m app.reset_admin``."""
    return asyncio.run(run(argv))


if __name__ == "__main__":
    sys.exit(main())
