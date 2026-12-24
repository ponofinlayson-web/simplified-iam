"""Operator password reset (``python -m app.reset_admin``)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.db as db_module
import app.reset_admin as reset_admin_module
from app.core.security import hash_password, verify_password
from app.models.user import User
from app.reset_admin import reset_password


async def _make_user(db: AsyncSession, username: str = "admin") -> User:
    user = User(
        username=username,
        email=f"{username}@localhost",
        password_hash=hash_password("old-password"),
        role="admin",
        must_change_password=True,
    )
    db.add(user)
    await db.commit()
    return user


async def test_reset_sets_new_hash_and_clears_forced_change(db: AsyncSession) -> None:
    await _make_user(db)

    user = await reset_password(db, "admin", "admin")

    assert user is not None
    assert verify_password("admin", user.password_hash)
    assert not verify_password("old-password", user.password_hash)
    assert user.must_change_password is False


async def test_reset_can_keep_forced_change(db: AsyncSession) -> None:
    await _make_user(db)

    user = await reset_password(db, "admin", "admin", must_change=True)

    assert user is not None
    assert user.must_change_password is True


async def test_reset_unknown_user_returns_none(db: AsyncSession) -> None:
    assert await reset_password(db, "ghost", "whatever") is None


async def test_reset_is_committed_for_a_fresh_session(
    db: AsyncSession, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await _make_user(db)
    await reset_password(db, "admin", "admin")

    async with session_maker() as fresh:
        reloaded = await fresh.scalar(select(User).where(User.username == "admin"))
        assert reloaded is not None
        assert verify_password("admin", reloaded.password_hash)
        assert reloaded.must_change_password is False


@pytest.mark.parametrize(
    ("argv", "expected_exit", "expected_must_change"),
    [
        (["--password", "admin"], 0, False),
        (["--password", "admin", "--must-change"], 0, True),
        (["--password", "admin", "--username", "ghost"], 1, None),
    ],
)
async def test_cli_run_uses_session_local(
    db: AsyncSession,
    session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    expected_exit: int,
    expected_must_change: bool | None,
) -> None:
    await _make_user(db)
    monkeypatch.setattr(db_module, "SessionLocal", session_maker)

    assert await reset_admin_module.run(argv) == expected_exit

    out = capsys.readouterr()
    if expected_exit == 0:
        assert "password reset for 'admin'" in out.out
        async with session_maker() as fresh:
            reloaded = await fresh.scalar(select(User).where(User.username == "admin"))
            assert reloaded is not None
            assert reloaded.must_change_password is expected_must_change
    else:
        assert "no user named 'ghost'" in out.err


def test_main_is_a_thin_sync_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    """``main`` only bridges to asyncio; the logic lives in ``run``."""
    calls: list[Any] = []

    async def fake_run(argv: list[str] | None) -> int:
        calls.append(argv)
        return 7

    monkeypatch.setattr(reset_admin_module, "run", fake_run)
    assert reset_admin_module.main(["--password", "x"]) == 7
    assert calls == [["--password", "x"]]
