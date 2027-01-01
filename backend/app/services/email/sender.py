"""SMTP sender: stdlib ``smtplib`` + ``email.message.EmailMessage`` only.

Design points the tests pin down:

- **Blocking I/O never touches the event loop.** Every send runs inside
  ``anyio.to_thread.run_sync``.
- **STARTTLS is fail-closed.** A failed upgrade raises; the code never falls back to plaintext
  and never sends credentials over an un-upgraded connection.
- **TLS verification defaults on.** ``verify_tls=False`` is allowed (a LAN relay with a
  self-signed cert is a legitimate setup) but must be an explicit choice; a custom CA in
  ``tls_ca_pem`` is loaded instead of disabled verification whenever it is present.
- **Errors are normalised** to a small vocabulary with a user-facing sentence, and never carry a
  secret, a token or a full configuration dump.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import secrets as secrets_module
import smtplib
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlencode

import anyio

from app.core.net import OutboundURLBlocked, assert_outbound_url
from app.services.email.settings_service import ResolvedEmailConfig

logger = logging.getLogger("simplified-iam.email")

MAX_RECIPIENTS = 50

ERROR_MESSAGES = {
    "dns": "The mail server name could not be resolved. Check the host name.",
    "connect": "The mail server could not be reached. Check the host and port.",
    "tls": "The TLS connection could not be established or verified. Check the certificate "
    "and the CA setting.",
    "auth": "The mail server rejected the credentials. Check the username, password or "
    "OAuth2 client.",
    "refused": "The mail server refused the connection. Check that the service is running and "
    "the port is open.",
    "timeout": "The mail server did not answer in time. Check the host, port and network.",
    "protocol": "The mail server answered with an unexpected reply.",
    "rejected": "The mail server refused to deliver the message to that recipient.",
    "not_configured": "Email is not configured yet. Set a host, port and from address first.",
    "no_recipients": "The message has no recipients.",
    "too_many_recipients": f"A message may address at most {MAX_RECIPIENTS} recipients.",
}


class EmailError(Exception):
    """A normalised delivery failure."""

    def __init__(self, code: str, detail: str | None = None) -> None:
        self.code = code if code in ERROR_MESSAGES else "protocol"
        self.detail = detail
        super().__init__(ERROR_MESSAGES.get(self.code, ERROR_MESSAGES["protocol"]))

    @property
    def message(self) -> str:
        """A user-facing sentence (the detail is logged separately, never shown with secrets)."""
        return ERROR_MESSAGES.get(self.code, ERROR_MESSAGES["protocol"])

    def __str__(self) -> str:  # pragma: no cover - repr helper
        return f"{self.code}: {self.message}"


@dataclass
class SendResult:
    """Outcome of one delivery attempt."""

    ok: bool
    message_id: str | None = None
    error_code: str | None = None
    error: str | None = None
    refused: dict[str, str] = field(default_factory=dict)


@dataclass
class StepResult:
    """One step of the connection diagnostic."""

    step: str
    ok: bool
    detail: str


@dataclass
class TestConnectionResult:
    """Result of the step-by-step connection test."""

    ok: bool
    steps: list[StepResult]
    error_code: str | None = None
    message: str | None = None
    detail: str | None = None


class _TokenCache:
    """In-process OAuth2 client-credentials token cache, refreshed 60 s before expiry."""

    def __init__(self) -> None:
        self._tokens: dict[tuple[str, str, str], tuple[str, float]] = {}

    def get(self, key: tuple[str, str, str]) -> str | None:
        entry = self._tokens.get(key)
        if entry is None:
            return None
        token, expires_at = entry
        if time.time() >= expires_at:
            self._tokens.pop(key, None)
            return None
        return token

    def put(self, key: tuple[str, str, str], token: str, expires_in: int | float) -> None:
        # Refresh 60 s before expiry so a slow SMTP conversation never outlives the token.
        self._tokens[key] = (token, time.time() + max(0, float(expires_in) - 60))

    def clear(self) -> None:
        self._tokens.clear()


_token_cache = _TokenCache()


class _Xoauth2Client:
    """SMTP ``AUTH XOAUTH2`` using a client-credentials token from ``oauth2_token_url``.

    The token endpoint is an HTTPS URL the operator supplied, so the same SSRF guard that
    protects every other outbound URL applies (``allow_private_urls`` keeps its meaning: a
    demo may point at an internal token server).
    """

    def __init__(self, config: ResolvedEmailConfig) -> None:
        self.config = config

    def _token_key(self) -> tuple[str, str, str]:
        return (
            self.config.token_url(),
            self.config.oauth2_client_id or "",
            self.config.oauth2_tenant or "",
        )

    def _fetch_token(self) -> tuple[str, int]:
        url = self.config.token_url()
        assert_outbound_url(url, field="oauth2_token_url")
        # OAuth2 token endpoints take a form-encoded body (RFC 6749 §4.4.2); Microsoft's
        # endpoint rejects JSON outright with AADSTS900144 "must contain grant_type".
        payload = urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self.config.oauth2_client_id,
                "client_secret": self.config.oauth2_client_secret,
                "scope": self.config.scope(),
            }
        ).encode()
        request = urllib.request.Request(  # noqa: S310
            url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(  # noqa: S310
                request, timeout=self.config.timeout_seconds
            ) as response:
                body = json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            raise EmailError("auth", f"token endpoint returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise EmailError("auth", f"token endpoint unreachable: {type(exc).__name__}") from exc
        token = body.get("access_token")
        if not token:
            raise EmailError("auth", "token response had no access_token")
        return str(token), int(body.get("expires_in", 3600))

    def token(self) -> str:
        key = self._token_key()
        cached = _token_cache.get(key)
        if cached:
            return cached
        token, expires_in = self._fetch_token()
        _token_cache.put(key, token, expires_in)
        return token

    def initial_response(self, username: str) -> bytes:
        """``base64("user=..\\x01auth=Bearer ..\\x01\\x01")`` — the XOAUTH2 initial response."""
        token = self.token()
        raw = f"user={username}\x01auth=Bearer {token}\x01\x01"
        return base64.b64encode(raw.encode())

    def forget(self) -> None:
        _token_cache.clear()


def _build_ssl_context(config: ResolvedEmailConfig) -> ssl.SSLContext:
    """Build the client context from ``verify_tls`` and ``tls_ca_pem``.

    ``ssl`` needs the CA as **str** PEM; bytes fail inside ``ssl`` with "cadata does not
    contain a certificate" (Phase B gotcha), and a value without ``-----BEGIN`` is treated as a
    file path.
    """
    if config.verify_tls and config.tls_ca_pem:
        context = ssl.create_default_context(cadata=config.tls_ca_pem)
        context.check_hostname = True
        return context
    if config.verify_tls:
        return ssl.create_default_context()
    # Explicit opt-out: the modal warns before saving and the audit entry records the change.
    return _insecure_context()


def _insecure_context() -> ssl.SSLContext:
    """Context for ``verify_tls=False`` (verification disabled, no CA override)."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _context_for(config: ResolvedEmailConfig) -> ssl.SSLContext:
    return _build_ssl_context(config)


def _helo(config: ResolvedEmailConfig) -> str:
    return config.helo_hostname or socket.getfqdn()


def _normalize(code: str, exc: BaseException | None) -> EmailError:
    """Map a low-level exception to a normalised :class:`EmailError` without leaking secrets."""
    if isinstance(exc, EmailError):
        return exc
    if isinstance(exc, (smtplib.SMTPAuthenticationError, smtplib.SMTPException)):
        text = str(exc)
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            return EmailError("auth", text)
        if isinstance(exc, smtplib.SMTPRecipientsRefused):
            return EmailError("rejected", text)
        if isinstance(exc, smtplib.SMTPResponseException):
            code = getattr(exc, "smtp_code", 0)
            if code in (421, 450, 451, 452, 421) or 500 <= code < 600:
                return EmailError("rejected", text)
        return EmailError("protocol", text)
    if isinstance(exc, (socket.gaierror,)):
        return EmailError("dns", str(exc))
    if isinstance(exc, ConnectionRefusedError):
        return EmailError("refused", str(exc))
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return EmailError("timeout", str(exc))
    if isinstance(exc, ssl.SSLError):
        return EmailError("tls", str(exc))
    if isinstance(exc, OSError):
        text = str(exc)
        if "refused" in text or "111" in text:
            return EmailError("refused", text)
        if "getaddrinfo" in text or "name or service" in text or "nodename nor servname" in text:
            return EmailError("dns", text)
        if "timed out" in text:
            return EmailError("timeout", text)
        return EmailError("connect", text)
    if isinstance(exc, OutboundURLBlocked):
        return EmailError("auth", "token endpoint blocked by the outbound URL guard")
    return EmailError("protocol", f"{type(exc).__name__}: {exc}")


def _recipients(to: list[str], cc: list[str] | None = None) -> list[str]:
    return [address for address in (list(to) + list(cc or [])) if address]


def build_message(
    *,
    to: list[str],
    subject: str,
    body_text: str,
    body_html: str | None = None,
    from_email: str,
    from_name: str | None = None,
    reply_to: str | None = None,
    headers: dict[str, str] | None = None,
    message_id: str | None = None,
) -> EmailMessage:
    """Build the MIME message with both alternatives and no injected headers."""
    message = EmailMessage()
    message["From"] = f"{from_name} <{from_email}>" if from_name else from_email
    message["To"] = ", ".join(to)
    message["Subject"] = subject
    if reply_to:
        message["Reply-To"] = reply_to
    if message_id:
        message["Message-ID"] = message_id
    for key, value in (headers or {}).items():
        # Guarded again here: an extra header is operator-supplied and must never carry CR/LF.
        if key.strip() and "\r" not in value and "\n" not in value:
            message[key] = value
    message.set_content(body_text)
    if body_html:
        message.add_alternative(body_html, subtype="html")
    return message


def _recipient_count(to: list[str], cc: list[str] | None) -> int:
    return len([address for address in (list(to) + list(cc or [])) if address])


def _validate_recipients(to: list[str], cc: list[str] | None) -> list[str]:
    addresses = _recipients(to, cc)
    if not addresses:
        raise EmailError("no_recipients")
    if len(addresses) > MAX_RECIPIENTS:
        raise EmailError("too_many_recipients")
    return addresses


def _apply_auth(client: smtplib.SMTP, config: ResolvedEmailConfig) -> None:
    """Authenticate according to ``auth`` (never on an un-upgraded STARTTLS connection)."""
    if config.transport_auth() == "password":
        client.login(config.username or config.from_email or "", config.secret or "")
    elif config.transport_auth() == "oauth2":
        oauth = _Xoauth2Client(config)
        username = config.username or config.from_email or ""
        # smtplib has no XOAUTH2 helper: send AUTH with the base64 initial response inline.
        response = oauth.initial_response(username).decode()
        code, text = client.docmd("AUTH", f"XOAUTH2 {response}")
        if code != 235:
            raise smtplib.SMTPAuthenticationError(code, text)


def _connect(config: ResolvedEmailConfig) -> smtplib.SMTP:
    """Open the connection, apply the transport security and authenticate.

    ``host`` and ``port`` are operator-configured; a private or LAN relay is allowed by design
    (the brief says so explicitly), so the SSRF guard does not apply to the SMTP host itself.
    """
    if not config.host:
        raise EmailError("not_configured")
    host = config.host
    port = config.port or (465 if config.security == "ssl" else 25)
    timeout = config.timeout_seconds or 15
    if config.security == "ssl":
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            host, port, context=_context_for(config), timeout=timeout
        )
    else:
        client = smtplib.SMTP(host, port, timeout=timeout)
        if config.security == "starttls":
            # Fail closed: a failed upgrade must abort, never continue in plaintext.
            client.starttls(context=_context_for(config))
    client.ehlo(_helo(config))
    _apply_auth(client, config)
    return client


def _extract_refused(exc: smtplib.SMTPRecipientsRefused) -> dict[str, str]:
    return {address: str(code) for address, code in exc.recipients.items()}


def _send_once(
    config: ResolvedEmailConfig, message: EmailMessage, to: list[str], cc: list[str] | None
) -> SendResult:
    """One attempt: connect, send, quit. Any failure is normalised into :class:`EmailError`."""
    _validate_recipients(to, cc)
    try:
        client = _connect(config)
    except (smtplib.SMTPException, OSError, OutboundURLBlocked, ssl.SSLError) as exc:
        error = _normalize("connect", exc)
        return SendResult(ok=False, error_code=error.code, error=error.message)
    try:
        try:
            client.send_message(message, from_addr=_envelope_sender(message))
        except smtplib.SMTPRecipientsRefused as exc:
            refused = _extract_refused(exc)
            return SendResult(
                ok=False,
                error_code="rejected",
                error=ERROR_MESSAGES["rejected"],
                refused=refused,
            )
        message_id = str(message.get("Message-ID") or "")
        return SendResult(ok=True, message_id=message_id or None)
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        error = _normalize("protocol", exc)
        return SendResult(ok=False, error_code=error.code, error=error.message)
    finally:
        # A failed QUIT after a successful DATA does not undo the delivery.
        with contextlib.suppress(smtplib.SMTPException, OSError, ssl.SSLError):
            client.quit()


def test_connection(config: ResolvedEmailConfig) -> TestConnectionResult:
    """Walk ``resolve → connect → starttls/tls → auth → quit`` and report each step."""
    steps: list[StepResult] = []
    if not config.host:
        return TestConnectionResult(
            ok=False,
            steps=[],
            error_code="not_configured",
            message=ERROR_MESSAGES["not_configured"],
        )
    # resolve
    try:
        socket.getaddrinfo(config.host, None, type=socket.SOCK_STREAM)
        steps.append(StepResult("resolve", True, f"{config.host} resolves"))
    except socket.gaierror as exc:
        steps.append(StepResult("resolve", False, ERROR_MESSAGES["dns"]))
        return TestConnectionResult(False, steps, "dns", ERROR_MESSAGES["dns"], exc)
    # connect + transport security + auth, one step at a time
    port = config.port or (465 if config.security == "ssl" else 25)
    timeout = config.timeout_seconds or 15
    client: smtplib.SMTP | None = None
    try:
        if config.security == "ssl":
            client = smtplib.SMTP_SSL(
                config.host, port, context=_context_for(config), timeout=timeout
            )
            steps.append(StepResult("tls", True, "implicit TLS established"))
        else:
            client = smtplib.SMTP(config.host, port, timeout=timeout)
            steps.append(StepResult("connect", True, f"connected to {config.host}:{port}"))
        if config.security == "starttls":
            try:
                client.starttls(context=_context_for(config))
                client.ehlo(_helo(config))
                steps.append(StepResult("starttls", True, "STARTTLS upgraded the connection"))
            except (smtplib.SMTPException, ssl.SSLError, OSError) as exc:
                error = _normalize("tls", exc)
                steps.append(StepResult("starttls", False, error.message))
                return TestConnectionResult(False, steps, error.code, error.message, exc)
        if client is not None:
            client.ehlo(_helo(config))
        if config.transport_auth() != "none":
            try:
                _apply_auth(client, config)
                steps.append(StepResult("auth", True, f"{config.auth} accepted"))
            except (smtplib.SMTPException, OutboundURLBlocked, OSError) as exc:
                error = _normalize("auth", exc)
                steps.append(StepResult("auth", False, error.message))
                return TestConnectionResult(False, steps, error.code, error.message, exc)
        else:
            steps.append(StepResult("auth", True, "no authentication required"))
    except (smtplib.SMTPException, OSError, ssl.SSLError, OutboundURLBlocked) as exc:
        error = _normalize("connect", exc)
        steps.append(StepResult("connect", False, error.message))
        return TestConnectionResult(False, steps, error.code, error.message, exc)
    try:
        client.quit()
        steps.append(StepResult("quit", True, "connection closed"))
    except (smtplib.SMTPException, OSError, ssl.SSLError):
        steps.append(StepResult("quit", True, "connection closed (server dropped QUIT)"))
    return TestConnectionResult(True, steps)


async def send_message(
    config: ResolvedEmailConfig,
    *,
    to: list[str],
    subject: str,
    body_text: str,
    body_html: str | None = None,
    cc: list[str] | None = None,
    message_id: str | None = None,
) -> SendResult:
    """Build and send one message, off the event loop. Never raises for a delivery failure."""
    addresses = _validate_recipients(to, cc)
    message = build_message(
        to=addresses,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        from_email=config.from_email or "simplified-iam@localhost",
        from_name=config.from_name,
        reply_to=config.reply_to,
        headers=config.headers,
        message_id=message_id or f"<{secrets_module.token_hex(16)}@simplified-iam.local>",
    )
    if config.envelope_from:
        # ``envelope_from`` overrides the SMTP MAIL FROM (bounces go to that address).
        message = _with_envelope_from(message, config.envelope_from)
    return await anyio.to_thread.run_sync(_send_once, config, message, addresses, None)


async def run_in_thread(func, *args: Any) -> Any:  # noqa: ANN001
    """Run a blocking helper off the event loop (used by the connection diagnostic)."""
    return await anyio.to_thread.run_sync(lambda: func(*args))


def _with_envelope_from(message: EmailMessage, envelope_from: str) -> EmailMessage:
    """Record the envelope sender in a private attribute read at MAIL FROM time."""
    setattr(message, "_sia_envelope_from", envelope_from)  # noqa: B010
    return message


def _envelope_sender(message: EmailMessage) -> str | None:
    """``envelope_from`` when configured, else None (smtplib derives it from the From header)."""
    value = getattr(message, "_sia_envelope_from", "")
    return str(value) if value else None


def clear_token_cache() -> None:
    """Drop cached OAuth2 tokens (tests, and after a configuration change)."""
    _token_cache.clear()
