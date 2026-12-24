"""LDAP connector tests with a fake ldap3 transport (no live directory needed)."""

from __future__ import annotations

import ssl

import pytest

import app.services.connectors as connectors_registry
import app.services.connectors.ldap_directory as ldap_module
from app.schemas.source import LDAPConfig
from app.services.connectors import ConnectorError, validate_config
from app.services.connectors.ldap_directory import (
    LDAPConnectorError,
    dn_to_cn,
    fetch,
)

BASE_CONFIG = {
    "url": "ldap://dc01.corp.example:389",
    "bind_dn": "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com",
    "base_dn": "dc=corp,dc=example,dc=com",
    "scope": "subtree",
    "filter": "(objectClass=person)",
    "page_size": 2,
    "account_attr": "sAMAccountName",
    "entitlements_attr": "memberOf",
    "group_base_dn": "ou=groups,dc=corp,dc=example,dc=com",
    "group_filter": "(objectClass=group)",
    "group_member_attr": "member",
    "ignore_bind_account": True,
}


class FakeEntry:
    """Minimal stand-in for an ldap3 entry."""

    def __init__(self, dn: str, attributes: dict) -> None:
        self.entry_dn = dn
        self.entry_attributes_as_dict = attributes


class FakeResult:
    def __init__(self, cookie: str | None = None) -> None:
        control = {"value": cookie} if cookie else None
        self.controls = {"1.2.840.113556.1.4.319": control} if control else {}


class FakeConnection:
    """Scripted ldap3 connection: pages of entries plus bind behaviour."""

    def __init__(
        self,
        pages,
        *,
        bind_result=True,
        group_pages=None,
        raise_on_bind=None,
        start_tls_result=True,
        raise_on_start_tls=None,
        raise_on_open=None,
    ):
        self.pages = list(pages)
        self.group_pages = list(group_pages or [])
        self._bind_result = bind_result
        self._raise_on_bind = raise_on_bind
        self._start_tls_result = start_tls_result
        self._raise_on_start_tls = raise_on_start_tls
        self._raise_on_open = raise_on_open
        self.bind_calls: list[dict] = []
        self.search_calls: list[dict] = []
        self.calls: list[str] = []
        self.result = FakeResult()
        self.entries: list[FakeEntry] = []
        self.bound = False
        self.unbind_called = False
        self.user = None
        self.password = None

    def open(self) -> bool:
        self.calls.append("open")
        if self._raise_on_open is not None:
            raise self._raise_on_open
        return True

    def start_tls(self) -> bool:
        self.calls.append("start_tls")
        if self._raise_on_start_tls is not None:
            raise self._raise_on_start_tls
        return self._start_tls_result

    def bind(self) -> bool:
        self.calls.append("bind")
        self.bind_calls.append({"user": self.user, "password": self.password})
        if self._raise_on_bind is not None:
            raise self._raise_on_bind
        self.bound = self._bind_result
        return self._bind_result

    def search(self, **kwargs) -> None:
        self.search_calls.append(kwargs)
        base = kwargs.get("search_base", "")
        if "ou=groups" in base:
            page = self.group_pages.pop(0) if self.group_pages else []
            self.entries = list(page)
            self.result = FakeResult()
            return
        page = self.pages.pop(0) if self.pages else []
        self.entries = list(page)
        cookie = "next" if self.pages else None
        self.result = FakeResult(cookie)

    def unbind(self) -> None:
        self.unbind_called = True


def _install(monkeypatch: pytest.MonkeyPatch, connection: FakeConnection) -> list:
    """Patch ldap3.Connection/Server and capture the connections created."""
    created: list[FakeConnection] = []

    def fake_connection(server, **kwargs):
        connection.user = kwargs.get("user")
        connection.password = kwargs.get("password")
        created.append(connection)
        return connection

    monkeypatch.setattr(ldap_module.ldap3, "Connection", fake_connection)
    monkeypatch.setattr(
        ldap_module.ldap3,
        "Server",
        lambda *args, **kwargs: object(),
    )
    return created


@pytest.mark.asyncio
async def test_fetch_pages_until_cookie_exhausted(monkeypatch: pytest.MonkeyPatch):
    page_one = [
        FakeEntry("cn=a,ou=users,dc=x", {"sAMAccountName": ["a"], "memberOf": []}),
        FakeEntry("cn=b,ou=users,dc=x", {"sAMAccountName": ["b"], "memberOf": []}),
    ]
    page_two = [
        FakeEntry("cn=c,ou=users,dc=x", {"sAMAccountName": ["c"], "memberOf": []}),
    ]
    connection = FakeConnection([page_one, page_two])
    _install(monkeypatch, connection)

    snapshot = await fetch(BASE_CONFIG, "secret")

    assert [record.native_id for record in snapshot.accounts] == ["a", "b", "c"]
    assert snapshot.pages == 2
    assert connection.unbind_called


@pytest.mark.asyncio
async def test_fetch_uses_paged_size_and_cookie(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[FakeEntry("cn=a,ou=users,dc=x", {"sAMAccountName": ["a"]})]])
    _install(monkeypatch, connection)

    await fetch(BASE_CONFIG, "secret")

    assert connection.search_calls[0]["paged_size"] == 2
    assert connection.search_calls[0]["paged_cookie"] is None
    assert connection.search_calls[0]["attributes"] == ["*", "memberOf"]


@pytest.mark.asyncio
async def test_fetch_respects_max_pages(monkeypatch: pytest.MonkeyPatch):
    pages = [[FakeEntry(f"cn=u{i},ou=users,dc=x", {"sAMAccountName": [f"u{i}"]})] for i in range(5)]
    connection = FakeConnection(pages)
    _install(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings(ldap_max_pages=2))

    snapshot = await fetch(BASE_CONFIG, "secret")

    assert snapshot.pages == 2
    assert len(snapshot.accounts) == 2


def _settings(**overrides):
    from app.core.settings import Settings

    return Settings(**overrides)


@pytest.mark.asyncio
async def test_fetch_skips_entries_without_account_attribute(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry("cn=a,ou=users,dc=x", {"sAMAccountName": ["a"]}),
        FakeEntry("cn=nogroup,ou=users,dc=x", {"someOtherAttr": ["x"]}),
        FakeEntry("ou=users,dc=x", {"ou": ["users"]}),
    ]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    snapshot = await fetch(BASE_CONFIG, "secret")

    assert [record.native_id for record in snapshot.accounts] == ["a"]
    assert snapshot.entries_skipped == 2


@pytest.mark.asyncio
async def test_fetch_excludes_bind_account(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry(
            "cn=svc-iam,ou=svc,ou=users,dc=corp,dc=example,dc=com",
            {"sAMAccountName": ["svc-iam"], "memberOf": []},
        ),
        FakeEntry("cn=jdoe,ou=users,dc=x", {"sAMAccountName": ["jdoe"]}),
    ]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    snapshot = await fetch(BASE_CONFIG, "secret")

    assert [record.native_id for record in snapshot.accounts] == ["jdoe"]
    assert snapshot.bind_account_skipped == 1


@pytest.mark.asyncio
async def test_fetch_can_include_bind_account(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry(
            "cn=svc-iam,ou=svc,ou=users,dc=corp,dc=example,dc=com",
            {"sAMAccountName": ["svc-iam"]},
        )
    ]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    snapshot = await fetch({**BASE_CONFIG, "ignore_bind_account": False}, "secret")

    assert [record.native_id for record in snapshot.accounts] == ["svc-iam"]


@pytest.mark.asyncio
async def test_fetch_maps_memberof_to_entitlement_names(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry(
            "cn=jdoe,ou=users,dc=x",
            {
                "sAMAccountName": ["jdoe"],
                "displayName": ["Jane Doe"],
                "mail": ["jdoe@corp.example.com"],
                "memberOf": [
                    "cn=Domain Admins,cn=Users,dc=corp,dc=example,dc=com",
                    "cn=Engineering,ou=Groups,dc=corp,dc=example,dc=com",
                ],
            },
        )
    ]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    snapshot = await fetch(BASE_CONFIG, "secret")

    record = snapshot.accounts[0]
    assert record.entitlements == ["Domain Admins", "Engineering"]
    assert record.display_name == "Jane Doe"
    assert record.email == "jdoe@corp.example.com"


@pytest.mark.asyncio
async def test_fetch_merges_group_search_into_catalog(monkeypatch: pytest.MonkeyPatch):
    entries = [FakeEntry("cn=jdoe,ou=users,dc=x", {"sAMAccountName": ["jdoe"], "memberOf": []})]
    groups = [
        FakeEntry(
            "cn=Engineering,ou=Groups,dc=corp,dc=example,dc=com",
            {
                "cn": ["Engineering"],
                "member": ["cn=jdoe,ou=users,dc=x"],
                "description": ["Engineering team"],
            },
        ),
        FakeEntry(
            "cn=Empty,ou=Groups,dc=corp,dc=example,dc=com",
            {"cn": ["Empty"], "member": []},
        ),
    ]
    connection = FakeConnection([entries], group_pages=[groups])
    _install(monkeypatch, connection)

    snapshot = await fetch(BASE_CONFIG, "secret")

    names = {group["name"] for group in snapshot.entitlements}
    assert {"Engineering", "Empty"} <= names
    engineering = next(g for g in snapshot.entitlements if g["name"] == "Engineering")
    assert engineering["member_count"] == 1
    assert engineering["description"] == "Engineering team"


@pytest.mark.asyncio
async def test_fetch_without_group_base_skips_group_search(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[FakeEntry("cn=a,ou=users,dc=x", {"sAMAccountName": ["a"]})]])
    _install(monkeypatch, connection)

    snapshot = await fetch({**BASE_CONFIG, "group_base_dn": None}, "secret")

    assert snapshot.entitlements == []
    assert all("ou=groups" not in call["search_base"] for call in connection.search_calls)


@pytest.mark.asyncio
async def test_fetch_account_attr_fallbacks(monkeypatch: pytest.MonkeyPatch):
    """sAMAccountName missing → fall back to uid, then mail, then cn."""
    entries = [
        FakeEntry("cn=a,ou=users,dc=x", {"uid": ["alice"]}),
        FakeEntry("cn=b,ou=users,dc=x", {"mail": ["bob@corp.example.com"]}),
        FakeEntry("cn=carol,ou=users,dc=x", {"cn": ["carol"]}),
    ]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    snapshot = await fetch(BASE_CONFIG, "secret")

    assert [record.native_id for record in snapshot.accounts] == [
        "alice",
        "bob@corp.example.com",
        "carol",
    ]


@pytest.mark.asyncio
async def test_fetch_uses_configured_account_attr(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry(
            "cn=a,ou=users,dc=x",
            {"uid": ["alice"], "sAMAccountName": ["ignored"], "mail": ["a@corp.example.com"]},
        )
    ]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    snapshot = await fetch({**BASE_CONFIG, "account_attr": "mail"}, "secret")

    assert snapshot.accounts[0].native_id == "a@corp.example.com"


@pytest.mark.asyncio
async def test_fetch_reports_invalid_credentials(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([], bind_result=False)
    _install(monkeypatch, connection)

    with pytest.raises(LDAPConnectorError, match="bind failed"):
        await fetch(BASE_CONFIG, "wrong-secret")


@pytest.mark.asyncio
async def test_fetch_reports_unreachable_host(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([], raise_on_bind=OSError("connection refused"))
    _install(monkeypatch, connection)

    with pytest.raises(LDAPConnectorError, match="Could not read from the LDAP server"):
        await fetch(BASE_CONFIG, "secret")


async def test_validate_maps_bad_dn(monkeypatch: pytest.MonkeyPatch):
    import ldap3

    connection = FakeConnection(
        [], raise_on_bind=ldap3.core.exceptions.LDAPInvalidDnError("bad dn")
    )
    _install(monkeypatch, connection)

    with pytest.raises(LDAPConnectorError, match="Invalid distinguished name"):
        await ldap_module.validate(BASE_CONFIG, "secret")


@pytest.mark.asyncio
async def test_validate_reports_bad_credentials(monkeypatch: pytest.MonkeyPatch):
    import ldap3

    connection = FakeConnection([], raise_on_bind=ldap3.core.exceptions.LDAPBindError("nope"))
    _install(monkeypatch, connection)

    with pytest.raises(LDAPConnectorError, match="bind failed"):
        await ldap_module.validate(BASE_CONFIG, "wrong")


@pytest.mark.asyncio
async def test_validate_returns_bind_and_search_summary(monkeypatch: pytest.MonkeyPatch):
    entries = [FakeEntry("cn=a,ou=users,dc=x", {"sAMAccountName": ["a"]})]
    connection = FakeConnection([entries])
    _install(monkeypatch, connection)

    result = await connectors_registry.test_connection("ldap", BASE_CONFIG, "secret")

    assert result["ok"] is True
    assert result["bind_dn"] == BASE_CONFIG["bind_dn"]
    assert result["sample_count"] == 1
    assert result["host"] == "dc01.corp.example"
    assert result["port"] == 389
    assert connection.search_calls[0]["size_limit"] == 1


@pytest.mark.asyncio
async def test_validate_no_matching_entries_is_not_an_error(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([])
    _install(monkeypatch, connection)

    result = await ldap_module.validate(BASE_CONFIG, "secret")

    assert result["ok"] is True
    assert result["sample_count"] == 0


@pytest.mark.asyncio
async def test_ldaps_url_implies_tls_and_port(monkeypatch: pytest.MonkeyPatch):
    config = LDAPConfig.model_validate({**BASE_CONFIG, "url": "ldaps://dc01.corp.example"})
    assert config.resolved_tls() is True
    assert config.resolved_port() == 636
    config = LDAPConfig.model_validate({**BASE_CONFIG, "url": None, "host": "dc01", "port": 10389})
    assert config.resolved_tls() is False
    assert config.resolved_port() == 10389


def test_dn_to_cn():
    assert dn_to_cn("cn=Domain Admins,cn=Users,dc=x") == "Domain Admins"
    assert dn_to_cn("ou=engineering,ou=groups,dc=x") == "engineering"
    assert dn_to_cn('cn="Doe, Jane",ou=users,dc=x') == "Doe, Jane"
    assert dn_to_cn("") == ""
    assert dn_to_cn("nonsense") == "nonsense"


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({**BASE_CONFIG, "url": "http://x"}, "url must start with ldap://"),
        ({**BASE_CONFIG, "url": None, "host": None}, "Either 'url' or 'host'"),
        ({**BASE_CONFIG, "scope": "everywhere"}, "scope must be one of"),
        ({**BASE_CONFIG, "page_size": 0}, "greater than or equal to 1"),
        ({**BASE_CONFIG, "bind_dn": ""}, "at least 1 character"),
    ],
)
def test_config_validation_errors(config, message):
    with pytest.raises(ConnectorError) as excinfo:
        validate_config("ldap", config)
    assert message in str(excinfo.value)


def test_connector_type_ldap_is_available():
    validate_config("ldap", BASE_CONFIG)


def test_connector_type_ldap_rejects_unknown_extra_shape():
    with pytest.raises(ConnectorError):
        validate_config("ldap", {"unexpected": True})


def test_connector_type_entra_is_registered():
    """Phase C: the Entra connector replaced the old 'later phase' stub."""
    validate_config("entra", {"tenant_id": "t", "client_id": "c"})
    with pytest.raises(ConnectorError, match="tenant"):
        validate_config("entra", {"tenant_id": "", "client_id": "c"})


def test_connector_type_web_api_is_registered():
    """Phase D: the generic Web API connector replaced the old 'later phase' stub."""
    validate_config(
        "web_api",
        {
            "base_url": "https://api.example.com",
            "accounts": {"endpoint": "/v1/users", "field_map": {"native_id": "id"}},
        },
    )
    with pytest.raises(ConnectorError, match="base_url"):
        validate_config("web_api", {})


# --- Transport security (§1a): StartTLS, mutual exclusion, fail-closed, guards ---


def _install_ordering(monkeypatch: pytest.MonkeyPatch, connection: FakeConnection):
    """Patch ldap3 so connection methods record their call order."""
    monkeypatch.setattr(ldap_module.ldap3, "Connection", lambda server, **kw: connection)
    monkeypatch.setattr(ldap_module.ldap3, "Server", lambda *args, **kwargs: object())


def _settings(env: str = "dev", allow_plaintext: bool = False, **overrides):
    from app.core.settings import Settings

    return Settings(env=env, ldap_allow_plaintext=allow_plaintext, **overrides)


@pytest.mark.asyncio
async def test_start_tls_call_order_is_open_starttls_bind(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())
    config = {**BASE_CONFIG, "start_tls": True}

    await ldap_module.validate(config, "secret")

    assert connection.calls == ["open", "start_tls", "bind"]


@pytest.mark.asyncio
async def test_ldaps_call_order_is_open_bind(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())
    config = {**BASE_CONFIG, "url": "ldaps://dc01.corp.example:636"}

    await ldap_module.validate(config, "secret")

    assert connection.calls == ["bind"]
    assert "start_tls" not in connection.calls


@pytest.mark.asyncio
async def test_plain_call_order_is_open_bind(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings(allow_plaintext=True))

    await ldap_module.validate(BASE_CONFIG, "secret")

    assert connection.calls == ["bind"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"url": "ldaps://dc01:636", "start_tls": True},
        {"url": "ldap://dc01:389", "use_tls": True, "start_tls": True},
    ],
    ids=["ldaps-url", "use-tls-flag"],
)
def test_start_tls_is_mutually_exclusive_with_ldaps(overrides):
    with pytest.raises(ValueError, match="start_tls cannot be combined"):
        LDAPConfig.model_validate({**BASE_CONFIG, **overrides})


@pytest.mark.asyncio
async def test_start_tls_refused_fails_closed_and_never_binds(monkeypatch: pytest.MonkeyPatch):
    import ldap3

    connection = FakeConnection(
        [[]],
        raise_on_start_tls=ldap3.core.exceptions.LDAPStartTLSError("protocol error"),
    )
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())
    config = {**BASE_CONFIG, "start_tls": True}

    with pytest.raises(LDAPConnectorError, match="does not support StartTLS"):
        await ldap_module.validate(config, "secret")

    assert "bind" not in connection.calls
    assert connection.unbind_called


@pytest.mark.asyncio
async def test_start_tls_returning_false_fails_closed(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]], start_tls_result=False)
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())

    with pytest.raises(LDAPConnectorError, match="does not support StartTLS"):
        await ldap_module.validate({**BASE_CONFIG, "start_tls": True}, "secret")

    assert "bind" not in connection.calls


@pytest.mark.asyncio
async def test_plaintext_rejected_in_production(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings(env="production"))

    with pytest.raises(ValueError, match="Plaintext LDAP is not allowed in production"):
        await ldap_module.validate(BASE_CONFIG, "secret")

    assert connection.calls == []


@pytest.mark.asyncio
async def test_plaintext_allowed_in_production_with_explicit_override(
    monkeypatch: pytest.MonkeyPatch,
):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(
        ldap_module, "get_settings", lambda: _settings(env="production", allow_plaintext=True)
    )

    result = await ldap_module.validate(BASE_CONFIG, "secret")

    assert result["encryption"] == "plain"
    assert any("not encrypted" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_tls_verify_false_emits_warning(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())
    config = {**BASE_CONFIG, "url": "ldaps://dc01:636", "tls_verify": False}

    result = await ldap_module.validate(config, "secret")

    assert result["encryption"] == "ldaps"
    assert result["tls_verify"] is False
    assert any("verification disabled" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_tls_verify_true_by_default_has_no_warning(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())

    result = await ldap_module.validate({**BASE_CONFIG, "url": "ldaps://dc01:636"}, "secret")

    assert result["tls_verify"] is True
    assert result["warnings"] == []


@pytest.mark.asyncio
async def test_pta_user_bind_uses_same_upgraded_connection(monkeypatch: pytest.MonkeyPatch):
    """PTA must go through open_connection: open -> start_tls -> bind for both binds."""
    from app.services import pta as pta_module

    connections: list[FakeConnection] = []

    def fake_connection(server, **kwargs):
        connection = FakeConnection([])
        connection.search = lambda **kw: None
        connection.user = kwargs.get("user")
        connection.password = kwargs.get("password")
        connection.entries = [FakeEntry("cn=jdoe,ou=users,dc=x", {"sAMAccountName": ["jdoe"]})]
        connections.append(connection)
        return connection

    monkeypatch.setattr(ldap_module.ldap3, "Connection", fake_connection)
    monkeypatch.setattr(ldap_module.ldap3, "Server", lambda *args, **kwargs: object())
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())

    result = await pta_module.authenticate(
        {**BASE_CONFIG, "start_tls": True}, "secret", "jdoe", "jdoepass"
    )

    assert result.dn == "cn=jdoe,ou=users,dc=x"
    assert len(connections) == 2
    # the service-account lookup and the user bind are each upgraded before the bind
    assert connections[0].calls == ["open", "start_tls", "bind"]
    assert connections[1].calls == ["open", "start_tls", "bind"]
    assert connections[1].user == result.dn
    assert connections[1].password == "jdoepass"


@pytest.mark.asyncio
async def test_pta_refuses_start_tls_downgrade(monkeypatch: pytest.MonkeyPatch):
    """A StartTLS refusal during PTA fails closed: no user password is sent."""
    import ldap3

    connection = FakeConnection(
        [[]], raise_on_start_tls=ldap3.core.exceptions.LDAPStartTLSError("refused")
    )
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())

    with pytest.raises(ldap_module.LDAPStartTLSError, match="does not support StartTLS"):
        await ldap_module.open_connection({**BASE_CONFIG, "start_tls": True}, "secret")

    assert "bind" not in connection.calls


@pytest.mark.asyncio
async def test_validate_requires_bind_password(monkeypatch: pytest.MonkeyPatch):
    connection = FakeConnection([[]])
    _install_ordering(monkeypatch, connection)
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())

    with pytest.raises(ValueError, match="bind password is required"):
        await ldap_module.validate(BASE_CONFIG, "")

    assert connection.calls == []


@pytest.mark.asyncio
async def test_connection_is_never_lazy(monkeypatch: pytest.MonkeyPatch):
    """ldap3 lazy connections defer the bind and report success without contacting the
    server, which would turn any password into a valid PTA credential."""
    captured: dict = {}

    def fake_connection(server, **kwargs):
        captured.update(kwargs)
        return FakeConnection([[]])

    monkeypatch.setattr(ldap_module.ldap3, "Connection", fake_connection)
    monkeypatch.setattr(ldap_module.ldap3, "Server", lambda *args, **kwargs: object())
    monkeypatch.setattr(ldap_module, "get_settings", lambda: _settings())

    ldap_module.open_connection(BASE_CONFIG, "secret")

    assert captured["lazy"] is False


def test_tls_ca_data_is_a_string():
    """ssl.create_default_context rejects bytes in cadata ("does not contain a
    certificate"), so inline PEM must be passed through as str."""
    config = LDAPConfig.model_validate(
        {
            **BASE_CONFIG,
            "url": "ldaps://dc01.corp.example:636",
            "tls_verify": True,
            "tls_ca_pem": "-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----",
        }
    )
    tls = ldap_module._tls_configuration(config)
    assert isinstance(tls.ca_certs_data, str)
    assert tls.ca_certs_path is None
    assert tls.validate == ssl.CERT_REQUIRED
