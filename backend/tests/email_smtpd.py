"""In-process SMTP servers for the email tests (aiosmtpd, dev-only dependency).

The server runs on its own thread and loop (that is what ``Controller`` does); the sender is
plain ``smtplib`` driven from a worker thread, so the two never share a loop.
"""

from __future__ import annotations

import base64
import socket
import ssl
from datetime import UTC, datetime

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

CAPTURED: list[dict] = []


def _decode_b64(value: str) -> str:
    try:
        return base64.b64decode(value).decode(errors="replace")
    except Exception:  # pragma: no cover - malformed input
        return ""


class Handler:
    """Capture every message; optionally require auth or refuse one recipient."""

    def __init__(self, *, require_auth: bool = False, refuse: str | None = None) -> None:
        self.require_auth = require_auth
        self.refuse = refuse
        self.auth_attempts = 0

    async def auth_PLAIN(self, server, args):  # noqa: N802, ANN001
        """Override the builtin PLAIN mechanism so credentials are checked here.

        Must return ``AuthResult``: a plain string return is the legacy protocol and any
        non-``None`` value counts as success (which would accept a wrong password).
        """
        self.auth_attempts += 1
        # ``AuthResult.handled`` defaults to True in aiosmtpd 1.4.x, which suppresses the
        # reply entirely; failures must pass handled=False so the client sees the 535.
        if len(args) < 2:
            return AuthResult(success=False, handled=False)
        # "authzid\0authcid\0password"
        parts = _decode_b64(args[1]).split("\0")
        username = parts[1] if len(parts) > 1 else ""
        password = parts[2] if len(parts) > 2 else ""
        if username == "mailer" and password == "app-password":
            server.session.authenticated = True
            return AuthResult(success=True, auth_data=username)
        return AuthResult(success=False, handled=False)

    async def auth_XOAUTH2(self, server, args):  # noqa: N802, ANN001
        """XOAUTH2 is not a builtin aiosmtpd mechanism: define it on the handler."""
        self.auth_attempts += 1
        if len(args) > 1 and "Bearer" in _decode_b64(args[1]):
            server.session.authenticated = True
            return AuthResult(success=True, auth_data="xoauth2")
        return AuthResult(success=False, handled=False)

    async def handle_RCPT(self, server, session, envelope, address, *args):  # noqa: N802, ANN001
        if self.require_auth and not getattr(session, "authenticated", False):
            return "530 Authentication required"
        if self.refuse and address == self.refuse:
            return "550 Mailbox unavailable"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):  # noqa: N802, ANN001
        CAPTURED.append(
            {
                "from": envelope.mail_from,
                "to": list(envelope.rcpt_tos),
                "data": envelope.original_content or b"",
                "received": datetime.now(UTC),
            }
        )
        return "250 Message accepted for delivery"


class SMTPServer:
    """A running aiosmtpd server on a free localhost port."""

    def __init__(
        self,
        *,
        tls: str = "none",
        certfile: str | None = None,
        keyfile: str | None = None,
        require_auth: bool = False,
        refuse: str | None = None,
    ) -> None:
        self.tls = tls
        self.certfile = certfile
        self.keyfile = keyfile
        self.handler = Handler(require_auth=require_auth, refuse=refuse)
        self.controller: Controller | None = None
        self.port = 0

    def _ssl_context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.certfile, self.keyfile)
        return context

    def start(self) -> SMTPServer:
        context = self._ssl_context() if self.tls != "none" and self.certfile else None
        # ``Controller`` verifies its own listener by connecting to ``port``, so port 0 (which
        # would pick a free port) cannot be used: allocate one first and close it again.
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = int(probe.getsockname()[1])
        self.controller = Controller(
            self.handler,
            hostname="127.0.0.1",
            port=self.port,
            ssl_context=context if self.tls == "ssl" else None,
            require_starttls=self.tls == "starttls",
            tls_context=context if self.tls == "starttls" else None,
            # aiosmtpd hides the AUTH extension unless the session is encrypted; the plain
            # fixture advertises AUTH so the sender's auth path is exercised without TLS.
            **({"auth_require_tls": False} if self.tls == "none" else {}),
        )
        self.controller.start()
        return self

    def stop(self) -> None:
        if self.controller is not None:
            self.controller.stop()
        CAPTURED.clear()
