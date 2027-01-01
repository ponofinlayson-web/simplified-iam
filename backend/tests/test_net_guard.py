"""SSRF guard for user-supplied outbound URLs (``app.core.net``).

The autouse ``stub_outbound_resolution`` fixture in conftest replaces DNS; these tests set the
addresses they need explicitly, so nothing here touches the network.
"""

from __future__ import annotations

import pytest

from app.core import net
from app.core.net import OutboundURLBlocked, assert_outbound_url

PRIVATE_ADDRESSES = [
    "127.0.0.1",
    "10.1.2.3",
    "172.16.0.5",
    "192.168.1.1",
    "169.254.169.254",  # cloud metadata endpoint
    "100.64.0.1",  # carrier-grade NAT: not is_private in ipaddress
    "::1",
    "fd00::1",
    "::ffff:127.0.0.1",  # IPv4-mapped loopback
]


@pytest.fixture
def resolves_to(monkeypatch):
    """Make every host resolve to the given addresses for the duration of a test."""

    def _apply(*addresses: str) -> None:
        monkeypatch.setattr(net, "_resolve_all", lambda host: addresses)

    return _apply


def test_public_https_is_allowed(resolves_to):
    resolves_to("8.8.8.8", "2607:f8b0::1")
    assert_outbound_url("https://graph.microsoft.com/v1.0/users")


def test_plain_http_is_refused_by_default(resolves_to):
    resolves_to("8.8.8.8")
    with pytest.raises(OutboundURLBlocked, match="must use https"):
        assert_outbound_url("http://example.com/v1.0")


@pytest.mark.parametrize("address", PRIVATE_ADDRESSES)
def test_non_public_address_is_refused(resolves_to, address):
    resolves_to(address)
    with pytest.raises(OutboundURLBlocked, match="private or non-routable"):
        assert_outbound_url("https://internal.example.com/")


def test_mixed_records_are_refused_when_any_is_private(resolves_to):
    resolves_to("8.8.8.8", "127.0.0.1")
    with pytest.raises(OutboundURLBlocked):
        assert_outbound_url("https://rebind.example.com/")


def test_literal_private_ip_is_refused(resolves_to):
    resolves_to("127.0.0.1")
    with pytest.raises(OutboundURLBlocked):
        assert_outbound_url("https://127.0.0.1/latest/meta-data")


def test_unresolvable_host_is_refused(monkeypatch):
    def _boom(host: str):
        raise OutboundURLBlocked(f"Host '{host}' does not resolve")

    monkeypatch.setattr(net, "_resolve_all", _boom)
    with pytest.raises(OutboundURLBlocked, match="does not resolve"):
        assert_outbound_url("https://no-such-host.invalid/")


def test_non_http_scheme_is_refused():
    with pytest.raises(OutboundURLBlocked, match="must use http or https"):
        assert_outbound_url("file:///etc/passwd")
    with pytest.raises(OutboundURLBlocked):
        assert_outbound_url("gopher://example.com/")


def test_missing_host_is_refused():
    with pytest.raises(OutboundURLBlocked, match="must include a host"):
        assert_outbound_url("https:///v1.0")


def test_allow_private_permits_http_and_private_hosts(resolves_to):
    resolves_to("127.0.0.1")
    assert_outbound_url("http://demo-connector:8080/v1.0", allow_private=True)
    assert_outbound_url("http://169.254.169.254/latest", allow_private=True)


def test_allow_private_still_refuses_other_schemes():
    with pytest.raises(OutboundURLBlocked, match="must use http or https"):
        assert_outbound_url("file:///etc/passwd", allow_private=True)


def test_allow_private_reads_the_setting(monkeypatch, resolves_to):
    from app.core.settings import get_settings

    resolves_to("127.0.0.1")
    settings = get_settings()
    monkeypatch.setattr(settings, "allow_private_urls", True, raising=False)
    assert_outbound_url("http://demo-connector:8080/v1.0")
    monkeypatch.setattr(settings, "allow_private_urls", False, raising=False)
    with pytest.raises(OutboundURLBlocked):
        assert_outbound_url("http://demo-connector:8080/v1.0")


def test_error_message_names_the_offending_field(resolves_to):
    resolves_to("10.0.0.1")
    with pytest.raises(OutboundURLBlocked, match="graph_base"):
        assert_outbound_url("https://example.com/", field="graph_base")


def test_resolution_is_cached(monkeypatch):
    calls: list[str] = []

    def _resolve(host: str):
        calls.append(host)
        return ("8.8.8.8",)

    monkeypatch.setattr(net, "_resolve_all", _resolve)
    net.clear_resolution_cache()
    try:
        assert_outbound_url("https://cached.example.com/a")
        assert_outbound_url("https://cached.example.com/b")
        assert_outbound_url("https://cached.example.com/c")
    finally:
        net.clear_resolution_cache()
    assert calls == ["cached.example.com"]
