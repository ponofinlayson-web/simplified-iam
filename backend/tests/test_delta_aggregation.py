"""Phase O2 delta aggregation: Entra / LDAP connectors and the sync_service merge."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

import app.services.connectors.ldap_directory as ldap_module
from app.models.account import Account
from app.models.source import DataSource
from app.services.connectors.delimited_file import MappedRecord
from app.services.connectors.entra import EntraResyncRequired
from app.services.connectors.entra import fetch as entra_fetch
from app.services.connectors.ldap_directory import fetch as ldap_fetch
from app.services.sync_service import _finalize_delta_records, _merge_delta_records

AUTHORITY = "https://login.microsoftonline.com/tenant-1/v2.0"
GRAPH = "https://graph.microsoft.com/v1.0"
ENTRA_CONFIG: dict[str, Any] = {
    "tenant_id": "tenant-1",
    "client_id": "client-1",
    "domain": "contoso.onmicrosoft.com",
    "graph_base": GRAPH,
    "authority": AUTHORITY,
    "page_size": 2,
    "include_app_roles": False,
    "include_directory_roles": False,
}


def _user(uid: str, upn: str) -> dict[str, Any]:
    return {
        "id": uid,
        "userPrincipalName": upn,
        "mail": upn,
        "displayName": upn.split("@")[0].title(),
        "givenName": upn.split("@")[0].title(),
        "surname": "Doe",
        "accountEnabled": True,
    }


# --- Entra delta ---------------------------------------------------------


class _DeltaTransport(httpx.MockTransport):
    """Stateful fake Graph delta endpoint: full first call, changed-only on the stored link."""

    def __init__(self, *, fail_next_delta: bool = False) -> None:
        self._fail_next_delta = fail_next_delta
        self.users_delta_calls = 0
        super().__init__(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        if "/memberOf" in url:
            return httpx.Response(200, json={"value": [{"id": "g1", "displayName": "Admins"}]})
        if "/users/delta" in url or "$deltatoken=users" in url:
            self.users_delta_calls += 1
            if self._fail_next_delta and "$deltatoken=users" in url:
                return httpx.Response(
                    410, json={"error": {"code": "resyncRequired", "message": "link expired"}}
                )
            if "$deltatoken=users" in url:
                return httpx.Response(
                    200,
                    json={
                        "value": [_user("u2", "bob@contoso.example")],
                        "@odata.deltaLink": f"{GRAPH}/users/delta?$deltatoken=users2",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "value": [
                        _user("u1", "alice@contoso.example"),
                        _user("u2", "bob@contoso.example"),
                        _user("u3", "cara@contoso.example"),
                    ],
                    "@odata.deltaLink": f"{GRAPH}/users/delta?$deltatoken=users",
                },
            )
        if "/groups/delta" in url or "$deltatoken=groups" in url:
            return httpx.Response(
                200,
                json={
                    "value": [{"id": "g1", "displayName": "Admins", "groupTypes": ["Security"]}],
                    "@odata.deltaLink": f"{GRAPH}/groups/delta?$deltatoken=groups",
                },
            )
        return httpx.Response(404, json={"error": {"message": "not found"}})


@pytest.mark.asyncio
async def test_entra_delta_first_run_is_full_and_captures_link():
    transport = _DeltaTransport()
    snapshot = await entra_fetch(
        ENTRA_CONFIG,
        "secret",
        transport=transport,
        delta={"users_delta_link": None, "groups_delta_link": None},
    )
    assert snapshot.delta["used_delta"] is False
    assert snapshot.delta["full"] is True
    assert snapshot.delta["records_fetched"] == 4  # 3 users + 1 group
    assert snapshot.delta["users_delta_link"] == f"{GRAPH}/users/delta?$deltatoken=users"
    assert snapshot.delta["groups_delta_link"] == f"{GRAPH}/groups/delta?$deltatoken=groups"
    assert snapshot.delta["mechanism"] == "graph_delta"
    assert {account.native_id for account in snapshot.accounts} == {"u1", "u2", "u3"}


@pytest.mark.asyncio
async def test_entra_delta_second_run_fetches_changed_subset_only():
    transport = _DeltaTransport()
    delta = {
        "users_delta_link": f"{GRAPH}/users/delta?$deltatoken=users",
        "groups_delta_link": f"{GRAPH}/groups/delta?$deltatoken=groups",
    }
    snapshot = await entra_fetch(ENTRA_CONFIG, "secret", transport=transport, delta=delta)
    assert snapshot.delta["used_delta"] is True
    assert snapshot.delta["full"] is False
    assert snapshot.delta["records_fetched"] == 2  # 1 changed user + 1 changed group
    assert {account.native_id for account in snapshot.accounts} == {"u2"}


@pytest.mark.asyncio
async def test_entra_delta_maps_removed_objects():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        if "/memberOf" in url:
            return httpx.Response(200, json={"value": []})
        if "/groups/delta" in url:
            return httpx.Response(
                200, json={"value": [], "@odata.deltaLink": f"{GRAPH}/groups/delta?$deltatoken=g"}
            )
        if "/users/delta" in url:
            return httpx.Response(
                200,
                json={
                    "value": [{"@removed": {"reason": "deleted"}, "id": "u9"}],
                    "@odata.deltaLink": f"{GRAPH}/users/delta?$deltatoken=u2",
                },
            )
        return httpx.Response(404, json={"error": {"message": "not found"}})

    snapshot = await entra_fetch(
        ENTRA_CONFIG,
        "secret",
        transport=httpx.MockTransport(handler),
        delta={
            "users_delta_link": f"{GRAPH}/users/delta?$deltatoken=u",
            "groups_delta_link": f"{GRAPH}/groups/delta?$deltatoken=g",
        },
    )
    assert snapshot.delta["removed_ids"] == ["u9"]
    assert snapshot.delta["records_fetched"] == 0


@pytest.mark.asyncio
async def test_entra_delta_resync_required_falls_back_to_full():
    transport = _DeltaTransport(fail_next_delta=True)
    delta = {
        "users_delta_link": f"{GRAPH}/users/delta?$deltatoken=users",
        "groups_delta_link": f"{GRAPH}/groups/delta?$deltatoken=groups",
    }
    snapshot = await entra_fetch(ENTRA_CONFIG, "secret", transport=transport, delta=delta)
    assert snapshot.delta["used_delta"] is False
    assert snapshot.delta["full"] is True
    assert transport.users_delta_calls == 2  # failed delta call + full re-read


def test_entra_resync_required_exception_is_mapped():
    assert isinstance(EntraResyncRequired("expired"), ValueError)


# --- LDAP delta ---------------------------------------------------------


class FakeEntry:
    def __init__(self, dn: str, attributes: dict) -> None:
        self.entry_dn = dn
        self.entry_attributes_as_dict = attributes


class FakeDeltaConnection:
    """Scripted connection that dispatches on search filter for the delta path."""

    def __init__(
        self, entries: list[FakeEntry], *, dirsync: bool = False, dirsync_cookie: str | None = None
    ) -> None:
        self._entries = entries
        self._dirsync = dirsync
        self._dirsync_cookie = dirsync_cookie
        self.search_calls: list[dict] = []
        self.entries: list[FakeEntry] = []
        self.result = type("R", (), {"controls": {}})()

    def open(self) -> bool:
        return True

    def start_tls(self) -> bool:
        return True

    def bind(self) -> bool:
        return True

    def search(self, **kwargs) -> None:
        self.search_calls.append(kwargs)
        search_filter = kwargs.get("search_filter", "")
        base = kwargs.get("search_base", "")
        if base == "":  # rootDSE probe
            supported = ["1.2.840.113556.1.4.841"] if self._dirsync else []
            self.entries = [FakeEntry("", {"supportedControl": supported})] if supported else []
            return
        if "modifyTimestamp>=" in search_filter or "uSNChanged>=" in search_filter:
            self.entries = [entry for entry in self._entries if self._changed(entry, search_filter)]
        else:
            self.entries = list(self._entries)
        if self._dirsync and "controls" in kwargs:
            self.result.controls = {"1.2.840.113556.1.4.841": {"value": self._dirsync_cookie}}
        else:
            self.result.controls = {}

    @staticmethod
    def _changed(entry: FakeEntry, search_filter: str) -> bool:
        attr = "uSNChanged" if "uSNChanged>=" in search_filter else "modifyTimestamp"
        value = (entry.entry_attributes_as_dict.get(attr) or [None])[0]
        return value is not None and str(value) >= search_filter.split(">=", 1)[1].rstrip(")")


LDAP_CONFIG = {
    "url": "ldap://dc01.corp.example:389",
    "bind_dn": "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com",
    "base_dn": "dc=corp,dc=example,dc=com",
    "scope": "subtree",
    "filter": "(objectClass=person)",
    "page_size": 100,
    "account_attr": "uid",
    "entitlements_attr": "memberOf",
    "ignore_bind_account": True,
    "delta_enabled": True,
}


def _install_ldap(monkeypatch: pytest.MonkeyPatch, connection: FakeDeltaConnection) -> None:
    monkeypatch.setattr(ldap_module.ldap3, "Connection", lambda *args, **kwargs: connection)
    monkeypatch.setattr(ldap_module.ldap3, "Server", lambda *args, **kwargs: object())


@pytest.mark.asyncio
async def test_ldap_delta_first_run_is_full_and_captures_watermark(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry("cn=a,ou=users,dc=x", {"uid": ["a"], "modifyTimestamp": ["20240101000000Z"]}),
        FakeEntry("cn=b,ou=users,dc=x", {"uid": ["b"], "modifyTimestamp": ["20240102000000Z"]}),
    ]
    connection = FakeDeltaConnection(entries)
    _install_ldap(monkeypatch, connection)

    snapshot = await ldap_fetch(LDAP_CONFIG, "secret", delta={"watermark": None, "cookie": None})

    assert snapshot.delta["used_delta"] is False
    assert snapshot.delta["full"] is True
    assert snapshot.delta["watermark"] == "20240102000000Z"
    assert snapshot.delta["mechanism"] == "modify_timestamp"
    assert snapshot.delta["current_ids"] == ["a", "b"]
    assert {record.native_id for record in snapshot.accounts} == {"a", "b"}


@pytest.mark.asyncio
async def test_ldap_delta_second_run_fetches_changed_only(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry("cn=a,ou=users,dc=x", {"uid": ["a"], "modifyTimestamp": ["20240101000000Z"]}),
        FakeEntry("cn=b,ou=users,dc=x", {"uid": ["b"], "modifyTimestamp": ["20240201000000Z"]}),
    ]
    connection = FakeDeltaConnection(entries)
    _install_ldap(monkeypatch, connection)

    snapshot = await ldap_fetch(
        LDAP_CONFIG, "secret", delta={"watermark": "20240102000000Z", "cookie": None}
    )

    assert snapshot.delta["used_delta"] is True
    assert snapshot.delta["records_fetched"] == 1
    assert {record.native_id for record in snapshot.accounts} == {"b"}
    assert snapshot.delta["watermark"] == "20240201000000Z"


@pytest.mark.asyncio
async def test_ldap_delta_prefers_usn_changed_for_ad(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry("cn=a,ou=users,dc=x", {"uid": ["a"], "uSNChanged": ["100"]}),
        FakeEntry("cn=b,ou=users,dc=x", {"uid": ["b"], "uSNChanged": ["200"]}),
    ]
    connection = FakeDeltaConnection(entries)
    _install_ldap(monkeypatch, connection)

    snapshot = await ldap_fetch(LDAP_CONFIG, "secret", delta={"watermark": "150", "cookie": None})

    assert snapshot.delta["mechanism"] == "modify_timestamp_usn"
    assert snapshot.delta["used_delta"] is True
    assert snapshot.delta["watermark"] == "200"
    assert {record.native_id for record in snapshot.accounts} == {"b"}


@pytest.mark.asyncio
async def test_ldap_dirsync_returns_changed_and_removed(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry("cn=del,ou=users,dc=x", {"uid": ["del"], "isDeleted": ["TRUE"]}),
        FakeEntry("cn=b,ou=users,dc=x", {"uid": ["b"], "memberOf": []}),
    ]
    connection = FakeDeltaConnection(entries, dirsync=True, dirsync_cookie="cookie-2")
    _install_ldap(monkeypatch, connection)

    snapshot = await ldap_fetch(
        LDAP_CONFIG, "secret", delta={"watermark": None, "cookie": "cookie-1"}
    )

    assert snapshot.delta["mechanism"] == "dirsync"
    assert snapshot.delta["used_delta"] is True
    assert snapshot.delta["removed_ids"] == ["del"]
    assert snapshot.delta["cookie"] == "cookie-2"
    assert {record.native_id for record in snapshot.accounts} == {"b"}


# --- sync_service merge -------------------------------------------------


async def _seed_source(db, *accounts: Account) -> DataSource:
    source = DataSource(name="delta-test", source_type="entra", connector_config={})
    db.add(source)
    await db.flush()
    for account in accounts:
        account.source_id = source.id
        account.entitlements = []
        db.add(account)
    await db.flush()
    return source


def _account(native_id: str, **attrs: Any) -> Account:
    account = Account(native_id=native_id)
    account.account_name = native_id
    account.email = f"{native_id}@example.com"
    account.attributes = dict(attrs)
    return account


async def test_merge_delta_rebuilds_full_snapshot(db):
    source = await _seed_source(
        db, _account("a", first_name="Alice"), _account("b", first_name="Bob")
    )
    changed_b = MappedRecord(native_id="b", account_name="b")
    changed_b.entitlements = ["Admins"]
    changed_b.attributes = {"first_name": "Bobby"}
    added_c = MappedRecord(native_id="c", account_name="c")

    full, removed = await _merge_delta_records(
        db, source, [changed_b, added_c], removed_ids=[], current_ids=["a", "b", "c"]
    )
    assert removed == 0
    assert {record.native_id for record in full} == {"a", "b", "c"}


async def test_merge_delta_drops_removed_ids(db):
    source = await _seed_source(db, _account("a"), _account("b"))
    full, removed = await _merge_delta_records(db, source, [], removed_ids=["b"], current_ids=None)
    assert removed == 1
    assert {record.native_id for record in full} == {"a"}


async def test_finalize_delta_records_sets_stats(db):
    source = await _seed_source(db, _account("a"), _account("b"))
    records, delta = await _finalize_delta_records(
        db,
        source,
        [MappedRecord(native_id="c", account_name="c")],
        {
            "used_delta": True,
            "full": False,
            "records_fetched": 1,
            "removed_ids": ["b"],
            "current_ids": None,
            "watermark": "20240201000000Z",
            "mechanism": "modify_timestamp",
        },
    )
    assert delta["records_changed"] == 2  # 1 changed + 1 removed
    assert delta["removed"] == 1
    assert {record.native_id for record in records} == {"a", "c"}
