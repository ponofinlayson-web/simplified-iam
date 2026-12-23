"""First-run admin bootstrap.

On startup, when no admin user exists:
- create one from ``SIA_BOOTSTRAP_ADMIN_PASSWORD`` (username ``SIA_BOOTSTRAP_ADMIN_USERNAME``);
- in development fall back to ``admin``/``admin`` with a logged warning;
- otherwise leave setup to the one-time ``POST /api/setup`` endpoint.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.core.settings import get_settings
from app.models.user import User

logger = logging.getLogger("simplified-iam.bootstrap")


async def admin_count(db: AsyncSession) -> int:
    """Count users with the admin role."""
    return int(
        await db.scalar(select(func.count()).select_from(User).where(User.role == "admin")) or 0
    )


async def user_count(db: AsyncSession) -> int:
    """Count all application users."""
    return int(await db.scalar(select(func.count()).select_from(User)) or 0)


async def needs_setup(db: AsyncSession) -> bool:
    """True when no application user exists yet."""
    return (await user_count(db)) == 0


async def bootstrap_admin(db: AsyncSession) -> User | None:
    """Create the first admin if required. Returns the created user, if any."""
    if await admin_count(db) > 0:
        return None
    settings = get_settings()
    username = settings.bootstrap_admin_username or "admin"
    password = settings.bootstrap_admin_password
    must_change = False
    if not password:
        if settings.env in {"dev", "test"}:
            password = "admin"
            must_change = True
            logger.warning(
                "No admin user found; created development admin %r with password %r. "
                "Set SIA_BOOTSTRAP_ADMIN_PASSWORD for production.",
                username,
                password,
            )
        else:
            logger.info(
                "No admin user found and no bootstrap password configured; use POST /api/setup."
            )
            return None
    user = User(
        username=username,
        email=f"{username}@localhost",
        password_hash=hash_password(password),
        role="admin",
        is_active=True,
        must_change_password=must_change,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    logger.info("Bootstrapped admin user %r", username)
    return user
