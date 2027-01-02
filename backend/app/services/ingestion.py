"""Audit-log ingestion connectors: Entra sign-ins, AWS CloudTrail, Okta system log (Phase Q).

Each connector normalizes its vendor log into ``ingested_events`` rows (deduped per connector by
the vendor's event id) with a best-effort identity correlation by email/UPN, and stores a
watermark cursor on the connector row. All transport goes through one injected ``send`` function
per connector — the default builds a real client, tests inject a fake, so no test touches the
network.

Watermarks: Entra ``createdDateTime ge`` (client-credentials token), CloudTrail a
``StartTime/EndTime`` window (SigV4-signed LookupEvents), Okta ``since`` (SSWS token + Link
paging). An empty first pull establishes the cursor at "now minus a lookback window" so a fresh
connector does not ingest a vendor's whole history.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.net import assert_outbound_url
from app.models.identity import Identity
from app.models.integrations import INGESTION_KINDS, IngestedEvent, IngestionConnector
from app.models.mixins import utcnow

logger = logging.getLogger("simplified-iam.ingestion")

ENTRA_TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
ENTRA_LOGS_URL = "https://graph.microsoft.com/v1.0/auditLogs/signIns"
CLOUDTRAIL_SERVICE = "cloudtrail"
OKTA_LOGS_PATH = "/api/v1/logs"
FIRST_PULL_LOOKBACK_MINUTES = 15
PAGE_LIMIT = 100

Send = Callable[..., Awaitable[Any]]


def _parse_iso(value: str | None) -> datetime | None:
    """Parse a vendor ISO-8601 timestamp into naive UTC (the house convention)."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _iso(value: datetime) -> str:
    """Naive UTC datetime → ISO-8601 with Z."""
    return value.replace(microsecond=0).isoformat() + "Z"


def _credential_json(connector: IngestionConnector) -> dict[str, Any]:
    try:
        data = json.loads(connector.credential or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def validate_config(kind: str, config: dict[str, Any]) -> str | None:
    """Shape validation for the non-secret config per kind."""
    if kind not in INGESTION_KINDS:
        return f"kind must be one of {', '.join(INGESTION_KINDS)}"
    required: dict[str, tuple[str, ...]] = {
        "entra_signins": ("tenant_id", "client_id"),
        "cloudtrail": (),  # region defaults to us-east-1
        "okta": ("domain",),
    }
    missing = [key for key in required.get(kind, ()) if not str(config.get(key) or "").strip()]
    if missing:
        return f"missing config keys: {', '.join(missing)}"
    return None


def validate_credential(kind: str, credential: dict[str, Any]) -> str | None:
    """Shape validation for the secret JSON per kind."""
    required: dict[str, tuple[str, ...]] = {
        "entra_signins": ("client_secret",),
        "cloudtrail": ("access_key_id", "secret_access_key"),
        "okta": ("token",),
    }
    missing = [key for key in required.get(kind, ()) if not str(credential.get(key) or "").strip()]
    if missing:
        return f"missing credential keys: {', '.join(missing)}"
    return None


def _default_send(url: str, *, method: str = "GET", **kwargs: Any) -> Any:
    """The real transport: one short-lived client per call (connectors run at minute cadence)."""

    async def _call() -> httpx.Response:
        async with httpx.AsyncClient(timeout=20) as client:
            return await client.request(method, url, **kwargs)

    return _call()


# ---------------------------------------------------------------- Entra sign-ins
async def fetch_entra(
    connector: IngestionConnector, send: Send | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Entra ID sign-in logs since the cursor (client credentials → Graph ``auditLogs/signIns``)."""
    send = send or _default_send
    config = connector.config or {}
    credential = _credential_json(connector)
    token_response = await send(
        ENTRA_TOKEN_URL.format(tenant=config.get("tenant_id")),
        method="POST",
        data={
            "grant_type": "client_credentials",
            "client_id": config.get("client_id"),
            "client_secret": credential.get("client_secret"),
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    if token_response.status_code != 200:
        raise RuntimeError(f"entra_token_http_{token_response.status_code}")
    token = token_response.json().get("access_token")
    if not token:
        raise RuntimeError("entra_token_missing")
    since = (connector.cursor or {}).get("since") or _iso(
        utcnow() - timedelta(minutes=FIRST_PULL_LOOKBACK_MINUTES)
    )
    events: list[dict[str, Any]] = []
    url: str | None = ENTRA_LOGS_URL + f"?$filter=createdDateTime ge {since}&$top={PAGE_LIMIT}"
    while url:
        response = await send(url, headers={"Authorization": f"Bearer {token}"})
        if response.status_code != 200:
            raise RuntimeError(f"entra_logs_http_{response.status_code}")
        body = response.json()
        for raw in body.get("value", []):
            events.append(_normalize_entra(raw))
        url = body.get("@odata.nextLink")
    new_cursor = {"since": _max_iso([event["occurred_at"] for event in events]) or since}
    return events, new_cursor


def _normalize_entra(raw: dict[str, Any]) -> dict[str, Any]:
    status = raw.get("status") or {}
    actor = (raw.get("userPrincipalName") or raw.get("userDisplayName") or "").strip() or None
    return {
        "occurred_at": _parse_iso(raw.get("createdDateTime")),
        "external_id": str(raw.get("id") or ""),
        "actor": actor,
        "actor_ip": raw.get("ipAddress"),
        "action": "signin." + ("success" if (status.get("errorCode") or 0) == 0 else "error"),
        "target": raw.get("appDisplayName") or None,
        "attributes": {
            "error_code": status.get("errorCode"),
            "error_message": status.get("failureDetail") or status.get("failureReason"),
            "app_id": raw.get("appId"),
            "client_app_used": raw.get("clientAppUsed"),
            "risk_level": raw.get("riskLevel"),
            "conditional_access_status": raw.get("conditionalAccessStatus"),
        },
    }


# ---------------------------------------------------------------- CloudTrail LookupEvents
def _sigv4_headers(
    *,
    access_key: str,
    secret_key: str,
    region: str,
    target: str,
    body: bytes,
    session_token: str | None = None,
    moment: datetime | None = None,
) -> dict[str, str]:
    """AWS SigV4 for one JSON-protocol POST (service ``cloudtrail``)."""
    now = moment or datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    host = f"cloudtrail.{region}.amazonaws.com"
    content_type = "application/x-amz-json-1.1"
    signed_headers = "content-type;host;x-amz-date;x-amz-target"
    if session_token:
        signed_headers += ";x-amz-security-token"
    canonical_headers = (
        f"content-type:{content_type}\nhost:{host}\nx-amz-date:{amz_date}\nx-amz-target:{target}\n"
    )
    if session_token:
        canonical_headers += f"x-amz-security-token:{session_token}\n"
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    scope = f"{date_stamp}/{region}/{CLOUDTRAIL_SERVICE}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ]
    )

    def _hmac(key: bytes, message: str) -> bytes:
        return hmac.new(key, message.encode(), hashlib.sha256).digest()

    k_date = _hmac(("AWS4" + secret_key).encode(), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, CLOUDTRAIL_SERVICE)
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": content_type,
        "X-Amz-Date": amz_date,
        "X-Amz-Target": target,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }
    if session_token:
        headers["X-Amz-Security-Token"] = session_token
    return headers


async def fetch_cloudtrail(
    connector: IngestionConnector, send: Send | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """CloudTrail ``LookupEvents`` over a cursor window (SigV4, JSON protocol)."""
    send = send or _default_send
    config = connector.config or {}
    credential = _credential_json(connector)
    region = str(config.get("region") or "us-east-1")
    cursor = connector.cursor or {}
    end = _parse_iso(cursor.get("end")) or utcnow()
    start = _parse_iso(cursor.get("start"))
    if start is None:
        start = end - timedelta(minutes=FIRST_PULL_LOOKBACK_MINUTES)
    target = "com.amazonaws.cloudtrail.v20131001.CloudTrail_20131101.LookupEvents"
    events: list[dict[str, Any]] = []
    next_token: str | None = cursor.get("next_token") or None
    new_cursor: dict[str, Any] = {"start": _iso(end), "end": _iso(end)}
    url = f"https://cloudtrail.{region}.amazonaws.com/"
    for _page in range(20):  # bounded pages per pull; the rest waits for the next tick
        body: dict[str, Any] = {
            "StartTime": _iso(start),
            "EndTime": _iso(end),
            "MaxResults": 50,
        }
        if next_token:
            body["NextToken"] = next_token
        payload = json.dumps(body).encode()
        headers = _sigv4_headers(
            access_key=str(credential.get("access_key_id")),
            secret_key=str(credential.get("secret_access_key")),
            region=region,
            target=target,
            body=payload,
            session_token=credential.get("session_token"),
        )
        response = await send(url, method="POST", content=payload, headers=headers)
        if response.status_code != 200:
            raise RuntimeError(f"cloudtrail_http_{response.status_code}: {response.text[:200]}")
        data = response.json()
        for raw in data.get("Events", []):
            events.append(_normalize_cloudtrail(raw))
        next_token = data.get("NextToken")
        if not next_token:
            break
    new_cursor["next_token"] = next_token
    return events, new_cursor


def _normalize_cloudtrail(raw: dict[str, Any]) -> dict[str, Any]:
    detail: dict[str, Any] = {}
    with contextlib.suppress(ValueError):
        detail = json.loads(raw.get("CloudTrailEvent") or "{}")
    identity = detail.get("userIdentity") or {}
    actor = raw.get("Username") or identity.get("userName") or identity.get("arn")
    resources = raw.get("Resources") or []
    target = None
    if resources:
        target = resources[0].get("resourceName")
    return {
        "occurred_at": _parse_iso(raw.get("EventTime")),
        "external_id": str(raw.get("EventId") or ""),
        "actor": str(actor).strip() if actor else None,
        "actor_ip": detail.get("sourceIPAddress"),
        "action": str(raw.get("EventName") or "event"),
        "target": target,
        "attributes": {
            "event_source": raw.get("EventSource"),
            "event_type": raw.get("EventType"),
            "aws_region": detail.get("awsRegion"),
            "access_key_id": (identity.get("accessKeyId") or "")[-8:] or None,
        },
    }


# ---------------------------------------------------------------- Okta system log
async def fetch_okta(
    connector: IngestionConnector, send: Send | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Okta system log since the cursor (SSWS token, Link-header paging)."""
    send = send or _default_send
    config = connector.config or {}
    credential = _credential_json(connector)
    raw_domain = str(config.get("domain") or "").strip("/")
    # An explicit ``http://`` scheme is a demo/mock opt-in (compose smokes); everything else is
    # https. The guard still applies to both branches (http only passes in demo mode).
    https_base = f"https://{raw_domain.removeprefix('https://')}"
    base = raw_domain if raw_domain.startswith("http://") else https_base
    assert_outbound_url(base)
    since = (connector.cursor or {}).get("since") or _iso(
        utcnow() - timedelta(minutes=FIRST_PULL_LOOKBACK_MINUTES)
    )
    headers = {"Authorization": f"SSWS {credential.get('token')}"}
    events: list[dict[str, Any]] = []
    url: str | None = f"{base}{OKTA_LOGS_PATH}?since={since}&limit={PAGE_LIMIT}"
    while url:
        response = await send(url, headers=headers)
        if response.status_code != 200:
            raise RuntimeError(f"okta_http_{response.status_code}: {response.text[:200]}")
        for raw in response.json():
            events.append(_normalize_okta(raw))
        url = _okta_next_link(response.headers.get("Link") or "")
    new_cursor = {"since": _max_iso([event["occurred_at"] for event in events]) or since}
    return events, new_cursor


def _okta_next_link(link_header: str) -> str | None:
    """The ``rel=next`` URL from an Okta Link header (or None)."""
    for part in link_header.split(","):
        if 'rel="next"' in part:
            start = part.find("<")
            end = part.find(">")
            if 0 <= start < end:
                return part[start + 1 : end]
    return None


def _normalize_okta(raw: dict[str, Any]) -> dict[str, Any]:
    actor_info = raw.get("actor") or {}
    targets = raw.get("target") or []
    first_target = targets[0] if targets else {}
    client = raw.get("client") or {}
    return {
        "occurred_at": _parse_iso(raw.get("published")),
        "external_id": str(raw.get("eventId") or ""),
        "actor": actor_info.get("login") or actor_info.get("displayName"),
        "actor_ip": client.get("ipAddress"),
        "action": str(raw.get("eventType") or "event"),
        "target": first_target.get("displayName") or first_target.get("type"),
        "attributes": {
            "outcome": (raw.get("outcome") or {}).get("result"),
            "severity": raw.get("severity"),
            "display_message": raw.get("displayMessage"),
            "transaction_id": str((raw.get("transaction") or {}).get("id") or "") or None,
        },
    }


def _max_iso(values: list[Any]) -> str | None:
    """The maximum of the normalized ``occurred_at`` values, rendered as ISO-8601 Z."""
    moments = [value for value in values if isinstance(value, datetime)]
    return _iso(max(moments)) if moments else None


FETCHERS: dict[str, Callable[[IngestionConnector, Send | None], Any]] = {
    "entra_signins": fetch_entra,
    "cloudtrail": fetch_cloudtrail,
    "okta": fetch_okta,
}


async def _correlate_identities(db: AsyncSession, actors: set[str]) -> dict[str, int]:
    """Map actor emails/UPNs to identity ids (best-effort, case-insensitive)."""
    mapping: dict[str, int] = {}
    for actor in actors:
        if not actor or "@" not in actor:
            continue
        identity_id = await db.scalar(
            select(Identity.id).where(Identity.email.ilike(actor.strip()))
        )
        if identity_id is not None:
            mapping[actor.strip().lower()] = int(identity_id)
    return mapping


async def pull_connector(
    db: AsyncSession, connector: IngestionConnector, *, send: Send | None = None
) -> dict[str, Any]:
    """One pull: fetch, normalize, dedupe-insert, correlate, advance the cursor. Commits."""
    fetcher = FETCHERS.get(connector.kind)
    if fetcher is None:
        raise ValueError(f"unknown connector kind: {connector.kind}")
    try:
        events, new_cursor = await fetcher(connector, send)
    except Exception as exc:  # noqa: BLE001 - a failed pull keeps the cursor and records why
        connector.last_error = str(exc) or exc.__class__.__name__
        connector.last_pulled_at = utcnow()
        await db.commit()
        return {"inserted": 0, "error": connector.last_error}

    identity_map = await _correlate_identities(db, {e["actor"] for e in events if e.get("actor")})
    inserted = 0
    duplicates = 0
    for event in events:
        if not event.get("external_id") or event.get("occurred_at") is None:
            continue
        row = IngestedEvent(
            connector_id=connector.id,
            occurred_at=event["occurred_at"],
            external_id=event["external_id"][:255],
            actor=event.get("actor"),
            actor_ip=event.get("actor_ip"),
            action=event["action"][:64],
            target=event.get("target"),
            attributes=event.get("attributes") or {},
            identity_id=identity_map.get(str(event.get("actor") or "").strip().lower()),
        )
        try:
            async with db.begin_nested():
                db.add(row)
                await db.flush()
            inserted += 1
        except Exception:  # noqa: BLE001 - the unique (connector, external_id) wins
            duplicates += 1
    connector.cursor = new_cursor
    connector.last_pulled_at = utcnow()
    connector.last_error = None
    from app.core.audit import append_audit

    await append_audit(
        db,
        actor="system",
        action="ingestion.pulled",
        entity_type="ingestion_connector",
        entity_id=connector.id,
        details={
            "kind": connector.kind,
            "fetched": len(events),
            "inserted": inserted,
            "duplicates": duplicates,
        },
    )
    await db.commit()
    return {"fetched": len(events), "inserted": inserted, "duplicates": duplicates}
