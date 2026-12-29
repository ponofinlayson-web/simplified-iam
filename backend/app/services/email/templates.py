"""Mail templates: plain Python, one shared layout, always a text alternative.

No template engine and no new runtime dependency: each template is a function that returns
``(subject, body_text, body_html)`` from a context dict. The layout carries the application
name and ``app_base_url`` so every button is an absolute link. Timestamps are rendered from a
UTC datetime into a readable form ("due 14 Jan 2027 17:00 UTC").
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

from app.core.settings import get_settings

TEMPLATE_KEYS = (
    "campaign_launched",
    "campaign_reminder",
    "campaign_overdue",
    "campaign_completed",
    "campaign_cancelled",
    "policy_message",
    "report_ready",
    "digest",
    "test_message",
)


def _e(value: Any) -> str:
    """HTML-escape a value for the HTML body."""
    return html.escape("" if value is None else str(value), quote=True)


def format_utc(value: datetime | str | None) -> str:
    """Render a UTC timestamp as ``14 Jan 2027 17:00 UTC``."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if not isinstance(value, datetime):
        return "—"
    return value.strftime("%d %b %Y %H:%M UTC").lstrip("0") if value else "—"


def _base_url() -> str:
    return (get_settings().app_base_url or "http://localhost:8095").rstrip("/")


def _app_name() -> str:
    return get_settings().app_name or "Simplified-IAM"


def _branding(context: dict[str, Any]) -> dict[str, Any] | None:
    return context.get("branding") or None


def _button(url: str, label: str, *, branding: dict[str, Any] | None = None) -> str:
    accent = (branding or {}).get("brand_color") or "#4f46e5"
    safe_url = _e(url)
    safe_label = _e(label)
    return (
        f'<p style="margin:24px 0 8px">'
        f'<a href="{safe_url}" style="background:{accent};border-radius:8px;color:#ffffff;'
        f'display:inline-block;font-weight:600;padding:10px 18px;text-decoration:none">'
        f"{safe_label}</a></p>"
    )


def _layout(
    title: str,
    intro: str,
    body_html: str,
    *,
    button_label: str,
    button_url: str,
    branding: dict[str, Any] | None = None,
) -> str:
    """Shared HTML shell: header, body, one primary button, footer."""
    brand = branding or {}
    accent = brand.get("brand_color") or "#4f46e5"
    app = _e(_app_name())
    logo = ""
    if brand.get("logo_url"):
        alt = _e(brand.get("logo_alt") or _app_name())
        logo = (
            f'<div style="margin-bottom:12px">'
            f'<img src="{_e(brand["logo_url"])}" alt="{alt}" '
            f'style="max-height:40px;max-width:200px;border:0"></div>'
        )
    signature = ""
    if brand.get("signature"):
        signature = (
            f'<p style="font-size:12px;color:#94a3b8;margin-top:16px">'
            f"&mdash; {_e(brand['signature'])}</p>"
        )
    return (
        '<!doctype html><html><body style="margin:0;padding:0;background:#f8fafc;'
        'font-family:ui-sans-serif,system-ui,-apple-system,Segoe UI,sans-serif">'
        f'<div style="max-width:560px;margin:0 auto;padding:24px">'
        f"{logo}"
        f'<div style="font-size:13px;font-weight:700;letter-spacing:.08em;text-transform:'
        f'uppercase;color:{accent}">{app}</div>'
        f'<h1 style="font-size:20px;line-height:1.3;margin:12px 0 8px;color:#0f172a">'
        f"{_e(title)}</h1>"
        f'<p style="font-size:14px;line-height:1.6;color:#334155;margin:0 0 16px">{intro}</p>'
        f"{body_html}"
        f"{_button(button_url, button_label, branding=brand)}"
        f'<p style="font-size:12px;color:#94a3b8;margin-top:24px">'
        f"This message was sent by {_e(_app_name())}, your identity governance system. "
        f"If you were not expecting it, contact your administrator.</p>"
        f"{signature}"
        f"</div></body></html>"
    )


def _text_layout(
    title: str,
    lines: list[str],
    *,
    button_label: str,
    button_url: str,
    branding: dict[str, Any] | None = None,
) -> str:
    app = _app_name()
    signature = ""
    if (branding or {}).get("signature"):
        signature = f"\n— {branding['signature']}"
    footer = (
        f"\n-- \n{app} — identity governance{signature}\n"
        "If you were not expecting this message, contact your administrator.\n"
    )
    body = "\n".join(line for line in lines if line)
    return f"{app}\n\n{title}\n\n{body}\n\n{button_label}: {button_url}\n{footer}"


def _campaign_link(campaign_id: Any, *, reviewer: bool = False) -> str:
    base = _base_url()
    if reviewer:
        return f"{base}/reviews?campaign_id={campaign_id}"
    return f"{base}/campaigns/{campaign_id}"


def _stats_lines(stats: dict[str, Any]) -> tuple[str, list[str]]:
    decided = int(stats.get("decided", 0))
    approved = int(stats.get("approved", 0))
    revoked = int(stats.get("revoked", 0))
    completion = stats.get("completion_percent", 0)
    html_body = (
        '<table style="border-collapse:collapse;font-size:14px;margin:8px 0 16px">'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Decided</td>'
        f'<td style="font-weight:600">{decided}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Approved</td>'
        f'<td style="font-weight:600">{approved}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Revoked</td>'
        f'<td style="font-weight:600">{revoked}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Completion</td>'
        f'<td style="font-weight:600">{_e(completion)}%</td></tr></table>'
    )
    lines = [
        f"Decided: {decided}",
        f"Approved: {approved}",
        f"Revoked: {revoked}",
        f"Completion: {completion}%",
    ]
    return html_body, lines


def campaign_launched(context: dict[str, Any]) -> tuple[str, str, str]:
    """Reviewer: a campaign has started and items are waiting."""
    name = context.get("campaign_name", "Campaign")
    campaign_id = context.get("campaign_id")
    scope = context.get("scope_summary") or "all sources"
    due = format_utc(context.get("due_at"))
    count = int(context.get("item_count", 0))
    reviewer_name = context.get("reviewer_name") or "there"
    subject = f"Certification campaign started: {name}"
    intro = (
        f"Hello {_e(reviewer_name)}, a certification campaign has been assigned to you and is "
        f"now open for review."
    )
    body_html = (
        '<table style="border-collapse:collapse;font-size:14px;margin:8px 0 16px">'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Scope</td>'
        f"<td>{_e(scope)}</td></tr>"
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Items to review</td>'
        f'<td style="font-weight:600">{count}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Due</td><td>{_e(due)}</td></tr>'
        "</table>"
    )
    link = _campaign_link(campaign_id, reviewer=True)
    html_out = _layout(
        subject,
        intro,
        body_html,
        button_label="Open my review queue",
        button_url=link,
        branding=_branding(context),
    )
    text_out = _text_layout(
        subject,
        [
            f"Hello {reviewer_name},",
            "",
            f'"{name}" is now open for review.',
            "",
            f"Scope: {scope}",
            f"Items to review: {count}",
            f"Due: {due}",
        ],
        button_label="Review it here",
        button_url=link,
        branding=_branding(context),
    )
    return subject, text_out, html_out


def campaign_reminder(context: dict[str, Any]) -> tuple[str, str, str]:
    """Reviewer: N days before the due date, with the pending count."""
    name = context.get("campaign_name", "Campaign")
    campaign_id = context.get("campaign_id")
    days = int(context.get("days_before", 0))
    pending = int(context.get("pending_count", 0))
    due = format_utc(context.get("due_at"))
    reviewer_name = context.get("reviewer_name") or "there"
    day_label = "today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}"
    subject = f"Reminder: {name} is due {day_label}"
    intro = (
        f"Hello {_e(reviewer_name)}, the certification campaign {_e(name)} is due {_e(day_label)} "
        f"and still has {pending} item{'s' if pending != 1 else ''} waiting for a decision."
    )
    body_html = (
        '<table style="border-collapse:collapse;font-size:14px;margin:8px 0 16px">'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Due</td><td>{_e(due)}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Pending items</td>'
        f'<td style="font-weight:600">{pending}</td></tr>'
        "</table>"
    )
    link = _campaign_link(campaign_id, reviewer=True)
    html_out = _layout(
        subject,
        intro,
        body_html,
        button_label="Review pending items",
        button_url=link,
        branding=_branding(context),
    )
    text_out = _text_layout(
        subject,
        [
            f"Hello {reviewer_name},",
            "",
            f'"{name}" is due {day_label}.',
            f"Pending items: {pending}",
            f"Due: {due}",
        ],
        button_label="Review it here",
        button_url=link,
        branding=_branding(context),
    )
    return subject, text_out, html_out


def campaign_overdue(context: dict[str, Any]) -> tuple[str, str, str]:
    """Reviewer (and optionally admins): the campaign is past its due date."""
    name = context.get("campaign_name", "Campaign")
    campaign_id = context.get("campaign_id")
    due = format_utc(context.get("due_at"))
    pending = int(context.get("pending_count", 0))
    reviewer_name = context.get("reviewer_name") or "there"
    subject = f"Overdue: {name} needs your decision"
    intro = (
        f"Hello {_e(reviewer_name)}, the certification campaign {_e(name)} was due {_e(due)} and "
        f"still has {pending} item{'s' if pending != 1 else ''} pending. Your administrator has "
        f"been notified."
    )
    body_html = (
        '<table style="border-collapse:collapse;font-size:14px;margin:8px 0 16px">'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Was due</td><td>{_e(due)}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Pending items</td>'
        f'<td style="font-weight:600">{pending}</td></tr>'
        "</table>"
    )
    link = _campaign_link(campaign_id, reviewer=True)
    html_out = _layout(
        subject,
        intro,
        body_html,
        button_label="Clear the backlog",
        button_url=link,
        branding=_branding(context),
    )
    text_out = _text_layout(
        subject,
        [
            f"Hello {reviewer_name},",
            "",
            f'"{name}" was due {due} and is now overdue.',
            f"Pending items: {pending}",
        ],
        button_label="Review it here",
        button_url=link,
        branding=_branding(context),
    )
    return subject, text_out, html_out


def _campaign_closed(
    context: dict[str, Any], *, verb: str, title_verb: str, button_label: str
) -> tuple[str, str, str]:
    name = context.get("campaign_name", "Campaign")
    campaign_id = context.get("campaign_id")
    stats = context.get("stats") or {}
    stats_html, stats_lines = _stats_lines(stats)
    creator = context.get("creator_name") or "there"
    subject = f"Campaign {verb}: {name}"
    intro = (
        f"Hello {_e(creator)}, the certification campaign {_e(name)} has been {verb}. "
        f"{_e(stats.get('decided', 0))} of {_e(stats.get('total', 0))} items were decided."
    )
    link = _campaign_link(campaign_id)
    html_out = _layout(
        f"Campaign {title_verb}",
        intro,
        stats_html,
        button_label=button_label,
        button_url=link,
        branding=_branding(context),
    )
    text_out = _text_layout(
        subject,
        [f"Hello {creator},", "", f'"{name}" has been {verb}.', ""] + stats_lines,
        button_label=button_label,
        button_url=link,
        branding=_branding(context),
    )
    return subject, text_out, html_out


def campaign_completed(context: dict[str, Any]) -> tuple[str, str, str]:
    """Creator: the campaign finished, with its decision statistics."""
    return _campaign_closed(
        context,
        verb="completed",
        title_verb="completed",
        button_label="Open the campaign report",
    )


def campaign_cancelled(context: dict[str, Any]) -> tuple[str, str, str]:
    """Creator: the campaign was cancelled (decisions so far are kept)."""
    return _campaign_closed(
        context,
        verb="cancelled",
        title_verb="cancelled",
        button_label="Open the campaign",
    )


def policy_message(context: dict[str, Any]) -> tuple[str, str, str]:
    """A notification-policy message: the policy's subject/intro plus the action link.

    The policy layer (``services.policies``) has already rendered the placeholders into
    ``subject`` / ``intro`` and resolved the absolute ``link``; this template only wraps them
    in the shared layout so every mail looks the same and always has a text alternative.
    """
    subject = str(context.get("subject") or "Notification")
    intro = str(context.get("intro") or "")
    # The HTML rendering (structured variables inserted unescaped), else the escaped text intro.
    intro_html = str(context.get("intro_html") or _e(intro))
    occurrence = int(context.get("occurrence", 1) or 1)
    title = subject if occurrence <= 1 else subject.replace(f"Reminder {occurrence - 1}: ", "")
    lines = [intro]
    for key in ("campaign_name", "identity_name", "item_name", "source_name"):
        value = context.get(key)
        if value:
            lines.append(f"{key.replace('_', ' ').capitalize()}: {value}")
    if context.get("due_date"):
        lines.append(f"Due: {context['due_date']}")
    detail_html = (
        '<table style="border-collapse:collapse;font-size:14px;margin:8px 0 16px">'
        + "".join(
            f'<tr><td style="padding:4px 16px 4px 0;color:#475569">'
            f"{_e(key.replace('_', ' ').capitalize())}</td><td>{_e(value)}</td></tr>"
            for key in ("campaign_name", "identity_name", "item_name", "source_name")
            if (value := context.get(key))
        )
        + (
            f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Due</td>'
            f"<td>{_e(context['due_date'])}</td></tr>"
            if context.get("due_date")
            else ""
        )
        + "</table>"
    )
    link = str(context.get("link") or _base_url())
    branding = _branding(context)
    return (
        subject,
        _text_layout(
            title,
            [line for line in lines if line],
            button_label="Open",
            button_url=link,
            branding=branding,
        ),
        _layout(
            title,
            intro_html,
            detail_html,
            button_label="Open",
            button_url=link,
            branding=branding,
        ),
    )


def report_ready(context: dict[str, Any]) -> tuple[str, str, str]:
    """A scheduled report is ready: a summary table and a link (no attachment)."""
    name = context.get("report_name", "Report")
    row_count = int(context.get("row_count", 0))
    columns = context.get("columns") or []
    rows = context.get("rows") or []
    generated = format_utc(context.get("generated_at"))
    link = str(context.get("link") or _base_url())
    subject = f"Report ready: {name}"

    table_html = '<table style="border-collapse:collapse;font-size:13px;margin:8px 0 16px">'
    table_html += (
        "<tr>"
        + "".join(
            f'<th style="padding:6px 12px;text-align:left;border-bottom:2px solid #e2e8f0">'
            f"{_e(column)}</th>"
            for column in columns
        )
        + "</tr>"
    )
    for row in rows:
        table_html += (
            "<tr>"
            + "".join(
                f'<td style="padding:6px 12px;border-bottom:1px solid #f1f5f9">{_e(value)}</td>'
                for value in row
            )
            + "</tr>"
        )
    if row_count > len(rows):
        table_html += (
            f'<tr><td colspan="{len(columns) or 1}" style="padding:6px 12px;color:#64748b">'
            f"… and {row_count - len(rows)} more row(s)</td></tr>"
        )
    table_html += "</table>"

    lines: list[str] = [f"{row_count} row(s) generated."]
    for row in rows[:10]:
        lines.append("  " + " | ".join("" if value is None else str(value) for value in row))

    intro = (
        f"A scheduled report ({_e(name)}) is ready. It has {row_count} "
        f"row{'s' if row_count != 1 else ''}. Open the link to download it."
    )
    html_out = _layout(subject, intro, table_html, button_label="Open the report", button_url=link)
    text_out = _text_layout(
        subject,
        [intro, "", f"Generated: {generated}", "", *lines],
        button_label="Download it here",
        button_url=link,
    )
    return subject, text_out, html_out


def test_message(context: dict[str, Any]) -> tuple[str, str, str]:
    """Admin test message: proves the whole path end to end."""
    app = _app_name()
    subject = f"{app} test message"
    when = format_utc(context.get("sent_at"))
    intro = f"This is a test message from {_e(app)}. If you can read this, outbound email works."
    body_html = (
        '<table style="border-collapse:collapse;font-size:14px;margin:8px 0 16px">'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Sent</td><td>{_e(when)}</td></tr>'
        f'<tr><td style="padding:4px 16px 4px 0;color:#475569">Recipient</td>'
        f"<td>{_e(context.get('recipient', ''))}</td></tr></table>"
    )
    html_out = _layout(
        "Test message",
        intro,
        body_html,
        button_label="Open the delivery log",
        button_url=f"{_base_url()}/settings/email",
        branding=_branding(context),
    )
    text_out = _text_layout(
        subject,
        [
            intro,
            "",
            f"Sent: {when}",
            f"Recipient: {context.get('recipient', '')}",
        ],
        button_label="Delivery log",
        button_url=f"{_base_url()}/settings/email",
        branding=_branding(context),
    )
    return subject, text_out, html_out


def digest(context: dict[str, Any]) -> tuple[str, str, str]:
    """A per-recipient digest listing every open item of one event (Phase K).

    The subject/intro are already rendered by the policy layer (the event's effective template,
    aggregated over the listed items); this template appends the item list below them and keeps a
    plain-text alternative. ``items`` entries carry ``title`` / ``detail`` / ``link``.
    """
    subject = str(context.get("subject") or "Notification")
    intro = str(context.get("intro") or "")
    intro_html = str(context.get("intro_html") or _e(intro))
    items = context.get("items") or []
    branding = _branding(context)
    accent = (branding or {}).get("brand_color") or "#4f46e5"
    link = str(context.get("link") or _base_url())

    lines: list[str] = [intro] if intro else []
    for item in items:
        lines.append(f"• {item['title']}")
        if item.get("detail"):
            lines.append(f"  {item['detail']}")
    text_out = _text_layout(
        subject,
        [line for line in lines if line],
        button_label="Open",
        button_url=link,
        branding=branding,
    )

    items_html = "<ul style='margin:16px 0;padding-left:20px'>"
    for item in items:
        href = _e(item.get("link") or link)
        detail = _e(item.get("detail") or "")
        items_html += (
            f"<li style='margin:8px 0'>"
            f"<a href='{href}' style='color:{accent};text-decoration:none;font-weight:600'>"
            f"{_e(item['title'])}</a>"
        )
        if detail:
            items_html += f"<div style='color:#475569;font-size:13px'>{detail}</div>"
        items_html += "</li>"
    items_html += "</ul>"
    html_out = _layout(
        subject,
        intro_html,
        items_html,
        button_label="Open",
        button_url=link,
        branding=branding,
    )
    return subject, text_out, html_out


TEMPLATES = {
    "campaign_launched": campaign_launched,
    "campaign_reminder": campaign_reminder,
    "campaign_overdue": campaign_overdue,
    "campaign_completed": campaign_completed,
    "campaign_cancelled": campaign_cancelled,
    "policy_message": policy_message,
    "report_ready": report_ready,
    "digest": digest,
    "test_message": test_message,
}


def render(template_key: str, context: dict[str, Any]) -> tuple[str, str, str]:
    """Render a template; unknown keys raise (a new template must be registered here)."""
    template = TEMPLATES.get(template_key)
    if template is None:
        raise KeyError(f"Unknown email template: {template_key}")
    return template(context)
