"""The dedicated worker runs migrations/bootstrap once and starts the scheduler without HTTP."""

from __future__ import annotations

import asyncio

from app import worker


async def test_worker_prepares_and_starts_scheduler(monkeypatch) -> None:
    prepared = False
    started: list[int] = []

    async def fake_prepare() -> None:
        nonlocal prepared
        prepared = True

    def fake_start(interval_seconds: int) -> asyncio.Task:
        started.append(interval_seconds)
        return asyncio.create_task(asyncio.sleep(0))

    monkeypatch.setattr(worker, "_prepare", fake_prepare)
    monkeypatch.setattr(worker, "start_scheduler", fake_start)

    await worker.run()

    assert prepared is True
    assert started == [30]  # default scheduler tick


def test_worker_has_no_http_app() -> None:
    """The worker module never imports or builds the FastAPI application."""
    assert not hasattr(worker, "app")
