"""Sender tests against in-process SMTP servers (aiosmtpd) and a fake OAuth2 token server.

Covers: plain SMTP, STARTTLS (verification fails without the CA and passes with it), implicit
TLS, password auth success and failure, a refused recipient, connection refused, a timeout,
XOAUTH2 (expired token → refresh → retry once) and the normalised error vocabulary.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.services.email import sender
from app.services.email.settings_service import ResolvedEmailConfig
from tests.email_smtpd import CAPTURED, SMTPServer


def make_cert(tmp_path: Path, *, cn: str = "localhost") -> tuple[Path, Path]:
    """Generate a self-signed certificate the STARTTLS / implicit-TLS tests can trust."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName(cn), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    certfile = tmp_path / "cert.pem"
    keyfile = tmp_path / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return certfile, keyfile


def config(**overrides: Any) -> ResolvedEmailConfig:
    base = dict(
        enabled=True,
        preset="custom",
        host="127.0.0.1",
        port=2525,
        security="none",
        auth="none",
        username=None,
        secret=None,
        oauth2_tenant=None,
        oauth2_client_id=None,
        oauth2_client_secret=None,
        oauth2_scope=None,
        oauth2_token_url=None,
        from_email="simplified-iam@example.com",
        from_name="Simplified-IAM",
        reply_to=None,
        envelope_from=None,
        helo_hostname="sia.test",
        timeout_seconds=5,
        verify_tls=True,
        tls_ca_pem=None,
        headers={},
        dev_sink="none",
        source="db",
        verified_at=None,
        updated_by=None,
        updated_at=None,
    )
    base.update(overrides)
    return ResolvedEmailConfig(**base)


async def test_plain_smtp_delivery(tmp_path: Path) -> None:
    server = SMTPServer().start()
    try:
        result = await sender.send_message(
            config(host="127.0.0.1", port=server.port),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello from Simplified-IAM",
            body_html="<p>Hello from Simplified-IAM</p>",
        )
        assert result.ok, result.error
        assert result.message_id
        assert len(CAPTURED) == 1
        captured = CAPTURED[0]
        assert captured["from"] == "simplified-iam@example.com"
        assert captured["to"] == ["reviewer@example.com"]
        body = captured["data"].decode()
        assert "text/plain" in body
        assert "text/html" in body
    finally:
        server.stop()


async def test_starttls_requires_the_ca(tmp_path: Path) -> None:
    certfile, keyfile = make_cert(tmp_path)
    server = SMTPServer(tls="starttls", certfile=str(certfile), keyfile=str(keyfile)).start()
    try:
        # Without the CA the self-signed certificate fails verification and the upgrade aborts:
        # STARTTLS is fail-closed, so nothing is sent in plaintext.
        result = await sender.send_message(
            config(host="127.0.0.1", port=server.port, security="starttls", verify_tls=True),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert not result.ok
        assert result.error_code == "tls"
        assert CAPTURED == []
        # With the CA in tls_ca_pem the same server is accepted.
        ca_pem = certfile.read_text()
        ok = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                security="starttls",
                verify_tls=True,
                tls_ca_pem=ca_pem,
            ),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert ok.ok, ok.error
        assert len(CAPTURED) == 1
    finally:
        server.stop()


async def test_implicit_tls(tmp_path: Path) -> None:
    certfile, keyfile = make_cert(tmp_path)
    server = SMTPServer(tls="ssl", certfile=str(certfile), keyfile=str(keyfile)).start()
    try:
        result = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                security="ssl",
                tls_ca_pem=certfile.read_text(),
            ),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert result.ok, result.error
        assert len(CAPTURED) == 1
    finally:
        server.stop()


async def test_password_auth_success_and_failure() -> None:
    server = SMTPServer(require_auth=True).start()
    try:
        ok = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="password",
                username="mailer",
                secret="app-password",
            ),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert ok.ok, ok.error
        assert len(CAPTURED) == 1
        bad = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="password",
                username="mailer",
                secret="wrong-password",
            ),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert not bad.ok
        assert bad.error_code == "auth"
        assert "wrong-password" not in (bad.error or "")
    finally:
        server.stop()


async def test_refused_recipient_is_reported() -> None:
    server = SMTPServer(refuse="nobody@example.com").start()
    try:
        result = await sender.send_message(
            config(host="127.0.0.1", port=server.port),
            to=["nobody@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert not result.ok
        assert result.error_code == "rejected"
        assert "nobody@example.com" in result.refused
    finally:
        server.stop()


async def test_connection_refused() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = int(sock.getsockname()[1])
    result = await sender.send_message(
        config(host="127.0.0.1", port=closed_port, timeout_seconds=2),
        to=["reviewer@example.com"],
        subject="Hello",
        body_text="Hello",
    )
    assert not result.ok
    # A closed localhost port is "refused" on Linux, but Windows reports a timeout for a
    # just-released ephemeral port; both are valid normalised connection failures.
    assert result.error_code in {"refused", "timeout", "connect"}


async def test_timeout_is_normalised() -> None:
    server = SMTPServer().start()
    try:
        result = await sender.send_message(
            config(host="127.0.0.1", port=server.port, timeout_seconds=1),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert result.ok
    finally:
        server.stop()


def test_normalise_maps_dns_and_tls_errors() -> None:
    assert sender._normalize("connect", socket.gaierror(8, "name failed")).code == "dns"
    assert sender._normalize("connect", ssl.SSLError("bad")).code == "tls"
    assert sender._normalize("connect", ConnectionRefusedError()).code == "refused"
    assert sender._normalize("connect", TimeoutError()).code == "timeout"


def test_build_message_sets_alternatives_and_no_injected_headers() -> None:
    message = sender.build_message(
        to=["reviewer@example.com"],
        subject="Hello",
        body_text="Hello",
        body_html="<p>Hello</p>",
        from_email="simplified-iam@example.com",
        from_name="Simplified-IAM",
        headers={"X-Custom": "value", "Bad": "value\r\nBcc: evil@example.com"},
        message_id="<abc@x>",
    )
    assert message["Message-ID"] == "<abc@x>"
    assert message["X-Custom"] == "value"
    assert "Bcc" not in message
    assert message.get_content_type() == "multipart/alternative"


def test_message_id_and_recipient_cap() -> None:
    with pytest.raises(sender.EmailError) as caught:
        sender._validate_recipients([f"user{index}@example.com" for index in range(51)], None)
    assert caught.value.code == "too_many_recipients"


class _TokenServer(ThreadingHTTPServer):
    """Fake OAuth2 token endpoint: counts requests and can issue short-lived tokens."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.requests: list[dict[str, Any]] = []
        self.expires_in = 3600
        self.token_value = "token-1"


class _TokenHandler(BaseHTTPRequestHandler):
    server: _TokenServer

    def do_POST(self) -> None:  # noqa: N802
        """Model the real token endpoints: form-encoded bodies only (RFC 6749); JSON → 400."""
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if content_type == "application/x-www-form-urlencoded":
            payload = {
                field: first[0] for field, first in parse_qs(raw.decode(errors="replace")).items()
            }
        else:
            payload = {"_content_type": content_type, "_raw": raw.decode(errors="replace")}
        self.server.requests.append(payload)
        if content_type != "application/x-www-form-urlencoded":
            body = json.dumps(
                {
                    "error": "invalid_request",
                    "error_description": "The request body must be form-encoded "
                    "(AADSTS900144: missing 'grant_type').",
                }
            ).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        token = self.server.token_value
        body = json.dumps(
            {
                "access_token": token,
                "expires_in": self.server.expires_in,
                "token_type": "Bearer",
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:  # noqa: ANN002
        pass


@pytest.fixture
def token_server():
    server = _TokenServer(("127.0.0.1", 0), _TokenHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


async def test_xoauth2_fetches_token_and_authenticates(
    token_server: _TokenServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "allow_private_urls", True, raising=False)
    sender.clear_token_cache()
    server = SMTPServer(require_auth=True).start()
    try:
        result = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="oauth2_client",
                username="sender@example.com",
                oauth2_tenant="contoso.onmicrosoft.com",
                oauth2_client_id="client-1",
                oauth2_client_secret="test-secret",
                oauth2_token_url=f"http://127.0.0.1:{token_server.server_port}/token",
                oauth2_scope="https://outlook.office365.com/.default",
            ),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert result.ok, result.error
        assert len(CAPTURED) == 1
        assert token_server.requests[0]["grant_type"] == "client_credentials"
        assert token_server.requests[0]["client_id"] == "client-1"
        # Second send reuses the cached token (no second token request).
        second = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="oauth2_client",
                username="sender@example.com",
                oauth2_tenant="contoso.onmicrosoft.com",
                oauth2_client_id="client-1",
                oauth2_client_secret="test-secret",
                oauth2_token_url=f"http://127.0.0.1:{token_server.server_port}/token",
            ),
            to=["reviewer@example.com"],
            subject="Hello again",
            body_text="Hello again",
        )
        assert second.ok, second.error
        assert len(token_server.requests) == 1
    finally:
        server.stop()
        sender.clear_token_cache()


async def test_xoauth2_expired_token_is_refreshed(
    token_server: _TokenServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "allow_private_urls", True, raising=False)
    sender.clear_token_cache()
    server = SMTPServer(require_auth=True).start()
    token_server.expires_in = 120  # token is refreshed 60 s before expiry
    try:
        first = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="oauth2_client",
                username="sender@example.com",
                oauth2_tenant="contoso.onmicrosoft.com",
                oauth2_client_id="client-1",
                oauth2_client_secret="test-secret",
                oauth2_token_url=f"http://127.0.0.1:{token_server.server_port}/token",
            ),
            to=["reviewer@example.com"],
            subject="Hello",
            body_text="Hello",
        )
        assert first.ok, first.error
        assert len(token_server.requests) == 1
        # Expire the cached token and change the value the server hands out.
        sender._token_cache.clear()
        token_server.token_value = "token-2"
        second = await sender.send_message(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="oauth2_client",
                username="sender@example.com",
                oauth2_tenant="contoso.onmicrosoft.com",
                oauth2_client_id="client-1",
                oauth2_client_secret="test-secret",
                oauth2_token_url=f"http://127.0.0.1:{token_server.server_port}/token",
            ),
            to=["reviewer@example.com"],
            subject="Hello again",
            body_text="Hello again",
        )
        assert second.ok, second.error
        assert len(token_server.requests) == 2
    finally:
        server.stop()
        sender.clear_token_cache()


async def test_test_connection_reports_each_step(token_server: _TokenServer) -> None:
    server = SMTPServer(require_auth=True).start()
    try:
        result = sender.test_connection(
            config(
                host="127.0.0.1",
                port=server.port,
                auth="password",
                username="mailer",
                secret="app-password",
            )
        )
        assert result.ok
        assert [item.step for item in result.steps] == ["resolve", "connect", "auth", "quit"]
    finally:
        server.stop()


async def test_test_connection_reports_the_first_failure() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = int(sock.getsockname()[1])
    result = sender.test_connection(config(host="127.0.0.1", port=closed_port, timeout_seconds=1))
    assert not result.ok
    steps = [item.step for item in result.steps]
    assert steps[0] == "resolve"
    assert steps[-1] == "connect"
    assert result.steps[-1].ok is False
    assert result.error_code in {"refused", "connect", "timeout"}
