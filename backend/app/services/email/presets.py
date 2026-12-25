"""Provider presets for the email settings modal.

A preset is **pre-fill only**: choosing one fills host, port, security, auth and a hint, and
every field stays editable. The vendor note and its documentation link live here, in data,
rather than in the UI component, so a note can be corrected without a frontend release and the
API can serve the same text to other clients.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.schemas.email import EmailSettingsIn


@dataclass(frozen=True)
class Preset:
    """One provider's recommended SMTP settings."""

    code: str
    label: str
    host: str | None
    port: int | None
    security: str
    auth: str
    note: str
    docs_url: str | None = None
    username_hint: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    sort_order: int = 0

    def to_payload(self) -> dict[str, Any]:
        """Fields the modal pre-fills, in the ``EmailSettingsIn`` shape."""
        payload: dict[str, Any] = {
            "preset": self.code,
            "host": self.host,
            "port": self.port,
            "security": self.security,
            "auth": self.auth,
        }
        payload.update(self.extra)
        if self.username_hint:
            payload["username"] = self.username_hint
        return payload


PRESETS: tuple[Preset, ...] = (
    Preset(
        code="m365",
        label="Microsoft 365 / Exchange Online",
        host="smtp.office365.com",
        port=587,
        security="starttls",
        auth="password",
        note=(
            "SMTP AUTH must be enabled for the mailbox. Microsoft is retiring basic auth, so "
            "prefer OAuth2 client credentials for tenants that block it."
        ),
        docs_url="https://learn.microsoft.com/exchange/mail-flow-best-practices/how-to-set-up-a-multifunction-device-or-application-to-send-email-using-microsoft-365-or-office-365",
        sort_order=10,
    ),
    Preset(
        code="gmail",
        label="Gmail",
        host="smtp.gmail.com",
        port=587,
        security="starttls",
        auth="password",
        note="Use an app password for accounts with two-factor authentication.",
        docs_url="https://support.google.com/a/answer/176600",
        sort_order=20,
    ),
    Preset(
        code="google_relay",
        label="Google Workspace SMTP relay",
        host="smtp-relay.gmail.com",
        port=587,
        security="starttls",
        auth="none",
        note="The relay must allow your sending IPs in the Google Admin console.",
        docs_url="https://support.google.com/a/answer/2956491",
        sort_order=30,
    ),
    Preset(
        code="ses",
        label="Amazon SES",
        host="email-smtp.<region>.amazonaws.com",
        port=587,
        security="starttls",
        auth="password",
        note=(
            "Create SMTP credentials in SES; the SMTP username is not the IAM user. "
            "Port 465 with implicit TLS also works."
        ),
        docs_url="https://docs.aws.amazon.com/ses/latest/dg/send-email-smtp.html",
        sort_order=40,
    ),
    Preset(
        code="sendgrid",
        label="SendGrid",
        host="smtp.sendgrid.net",
        port=587,
        security="starttls",
        auth="password",
        note="Username is `apikey`; the password is your API key.",
        username_hint="apikey",
        docs_url="https://www.sendgrid.com/docs/for-developers/sending-email/getting-started-smtp/",
        sort_order=50,
    ),
    Preset(
        code="mailgun",
        label="Mailgun",
        host="smtp.mailgun.org",
        port=587,
        security="starttls",
        auth="password",
        note="SMTP credentials are issued per sending domain.",
        docs_url="https://documentation.mailgun.com/docs/mailgun/user-manual/get-started/sending-messages#smtp",
        sort_order=60,
    ),
    Preset(
        code="postmark",
        label="Postmark",
        host="smtp.postmarkapp.com",
        port=587,
        security="starttls",
        auth="password",
        note="Use the server API token as the password.",
        docs_url="https://postmarkapp.com/support/article/1014-send-email-with-smtp",
        sort_order=70,
    ),
    Preset(
        code="brevo",
        label="Brevo",
        host="smtp-relay.brevo.com",
        port=587,
        security="starttls",
        auth="password",
        note="Use your SMTP key as the password.",
        docs_url="https://help.brevo.com/hc/en-us/articles/209467485-What-is-the-SMTP-relay-and-how-can-I-use-it",
        sort_order=80,
    ),
    Preset(
        code="zoho",
        label="Zoho Mail",
        host="smtp.zoho.com",
        port=465,
        security="ssl",
        auth="password",
        note="Use smtp.zoho.eu or smtp.zoho.in for those regions.",
        docs_url="https://www.zoho.com/mail/help/administrator/email-hosting/smtpConfiguration.html",
        sort_order=90,
    ),
    Preset(
        code="yahoo",
        label="Yahoo / AOL",
        host="smtp.mail.yahoo.com",
        port=465,
        security="ssl",
        auth="password",
        note="An app password is required.",
        docs_url="https://help.yahoo.com/kb/generate-app-password-sln15220.html",
        sort_order=100,
    ),
    Preset(
        code="self_hosted",
        label="Self-hosted relay (Postfix, Exchange, LAN)",
        host=None,
        port=587,
        security="starttls",
        auth="none",
        note=(
            "Internal relay names and private IPs are allowed by design. Port 25 for plain "
            "SMTP, 587 for STARTTLS, 465 for implicit TLS."
        ),
        docs_url=None,
        sort_order=110,
    ),
    Preset(
        code="mailpit",
        label="Local development (Mailpit)",
        host="mailpit",
        port=1025,
        security="none",
        auth="none",
        note="Compose profile `mailpit`: messages are caught locally and never leave the host.",
        docs_url="https://github.com/axllent/mailpit",
        sort_order=120,
    ),
    Preset(
        code="custom",
        label="Custom",
        host=None,
        port=None,
        security="none",
        auth="none",
        note="Enter every setting by hand for any SMTP server.",
        docs_url=None,
        sort_order=1000,
    ),
)

PRESET_CODES = tuple(preset.code for preset in PRESETS)
PRESETS_BY_CODE = {preset.code: preset for preset in PRESETS}


def preset_payload(code: str) -> dict[str, Any]:
    """Pre-fill fields for a preset code; unknown codes fall back to custom."""
    preset = PRESETS_BY_CODE.get(code)
    if preset is None:
        return dict(PRESETS_BY_CODE["custom"].to_payload())
    return dict(preset.to_payload())


def presets_out() -> list[dict[str, Any]]:
    """Every preset in the ``PresetOut`` shape (validated by the schema in the router)."""
    return [
        {
            "code": preset.code,
            "label": preset.label,
            "host": preset.host,
            "port": preset.port,
            "security": preset.security,
            "auth": preset.auth,
            "note": preset.note,
            "docs_url": preset.docs_url,
            "username_hint": preset.username_hint,
            "sort_order": preset.sort_order,
        }
        for preset in PRESETS
    ]


def preset_settings(code: str, **overrides: Any) -> EmailSettingsIn:
    """Build a valid ``EmailSettingsIn`` from a preset, with optional overrides."""
    preset = PRESETS_BY_CODE.get(code) or PRESETS_BY_CODE["custom"]
    payload = preset.to_payload()
    payload.update(
        {
            "enabled": True,
            "from_email": overrides.pop("from_email", "simplified-iam@example.com"),
            "from_name": overrides.pop("from_name", "Simplified-IAM"),
        }
    )
    payload.update(overrides)
    return EmailSettingsIn.model_validate(payload)
