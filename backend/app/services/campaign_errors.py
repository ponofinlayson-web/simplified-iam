"""Domain error raised by the campaign service, mapped to an HTTP response by the router."""

from __future__ import annotations


class CampaignError(Exception):
    """A rule violation with its HTTP status code (404 / 409 / 400 / 403 / 422)."""

    def __init__(self, status_code: int, detail: str, *, code: str | None = None) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
