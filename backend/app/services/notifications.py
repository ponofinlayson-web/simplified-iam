"""Notification entry points re-exported for the routers (the implementation lives in ``email``)."""

from app.services.email.notifications import (
    admin_recipients,
    creator_recipients,
    due_soon,
    notify_campaign_closed,
    notify_campaign_launched,
    scan_campaigns,
    scope_summary,
    sweep_completed_campaigns,
)

__all__ = [
    "admin_recipients",
    "creator_recipients",
    "due_soon",
    "notify_campaign_closed",
    "notify_campaign_launched",
    "scan_campaigns",
    "scope_summary",
    "sweep_completed_campaigns",
]
