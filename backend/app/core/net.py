"""Outbound-request guard for user-supplied URLs.

The application lets an administrator point a source at an arbitrary HTTPS endpoint (an Entra
authority, a Graph base, a Web API base URL). Without a guard that is a server-side request
forgery primitive: a crafted URL makes the app's own network position, not the user's, the
origin of the request, which is how internal-only services get reached.

The rule is simple and deny-by-default:

- ``https`` is required. Plaintext ``http`` is only honoured when private targets are allowed
  (the mock tenant runs on the compose network over plain HTTP).
- Hosts that resolve to loopback, private, link-local or otherwise non-global addresses are
  rejected unless ``SIA_ALLOW_PRIVATE_URLS=true``.

Hostname resolution is attempted but never trusted blindly: a name that fails to resolve is
rejected (an attacker-chosen name must not sneak past on a resolver error), and a name with
several A/AAAA records is rejected if *any* address is non-global, which closes the classic
"mixed DNS rebinding" trick.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import threading
import time
from urllib.parse import urlsplit

from app.core.settings import get_settings

logger = logging.getLogger(__name__)

RESOLVED_TTL_SECONDS = 60.0
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


class OutboundURLBlocked(RuntimeError):
    """Raised when a user-supplied URL points at a target the app refuses to call."""


_resolved: dict[str, tuple[float, tuple[str, ...]]] = {}
_lock = threading.Lock()


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for addresses that are globally routable.

    ``ipaddress`` treats the shared-address space (100.64.0.0/10, carrier-grade NAT) as neither
    private nor reserved, so it needs an explicit check — it is a common internal range.
    """
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if isinstance(address, ipaddress.IPv4Address) and address in _CGNAT:
        return False
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def _resolve_all(host: str) -> tuple[str, ...]:
    """Resolve every A/AAAA record for ``host``; raise :class:`OutboundURLBlocked` when none."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise OutboundURLBlocked(f"Host '{host}' does not resolve") from exc
    seen: list[str] = []
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        text = str(address)
        if text not in seen:
            seen.append(text)
    if not seen:
        raise OutboundURLBlocked(f"Host '{host}' does not resolve")
    return tuple(seen)


def _resolve(host: str) -> tuple[str, ...]:
    """Resolve with a short TTL cache so a paged sync does not hammer the resolver."""
    now = time.monotonic()
    with _lock:
        cached = _resolved.get(host)
        if cached and cached[0] > now:
            return cached[1]
    addresses = _resolve_all(host)
    with _lock:
        _resolved[host] = (now + RESOLVED_TTL_SECONDS, addresses)
    return addresses


def assert_outbound_url(
    url: str,
    *,
    allow_private: bool | None = None,
    field: str = "url",
) -> None:
    """Raise :class:`OutboundURLBlocked` unless ``url`` is a safe outbound target.

    ``allow_private`` defaults to the ``SIA_ALLOW_PRIVATE_URLS`` setting. ``field`` names the
    offending setting so the error message is actionable in the API response.
    """
    if allow_private is None:
        allow_private = get_settings().allow_private_urls

    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise OutboundURLBlocked(f"{field} must use http or https")
    if not parts.hostname:
        raise OutboundURLBlocked(f"{field} must include a host")
    if allow_private:
        # Demo mode: still refuse non-HTTP schemes, but allow any host or port.
        return
    if parts.scheme == "http":
        raise OutboundURLBlocked(f"{field} must use https")
    for raw in _resolve(parts.hostname):
        if not _is_public(ipaddress.ip_address(raw)):
            raise OutboundURLBlocked(
                f"{field} resolves to a private or non-routable address; set "
                "SIA_ALLOW_PRIVATE_URLS=true only for a local demo"
            )
    logger.debug("outbound url allowed: %s", url)


def clear_resolution_cache() -> None:
    """Drop cached DNS answers (tests, and long-running processes after a network change)."""
    with _lock:
        _resolved.clear()
