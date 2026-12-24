"""Pass-through authentication tests: PTA service + login flow integration."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import select

import app.services.pta as pta_module
from app.models.audit import AuditEntry
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource
from app.models.user import User
from app.services.pta import PTAError, authenticate, build_user_filter

LDAP_CFG = {
    "url": "ldap://directory:389",
    "bind_dn": "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com",
    "base_dn": "dc=corp,dc=example,dc=com",
    "filter": "(objectClass=posixAccount)",
    "account_attr": "uid",
    "group_base_dn": "ou=groups,dc=corp,dc=example,dc=com",
    "group_filter": "groupOfUniqueNames",
    "group_member_attr": "uniqueMember",
    "page_size": 100,
}


class FakeEntry:
    """Minimal stand-in for an ldap3 entry."""

    def __init__(self, dn: str, attributes: dict) -> None:
        self.entry_dn = dn
        self.entry_attributes_as_dict = attributes


class FakePtaConnection:
    """Scripted connection used by both the service bind and the user bind."""

    def __init__(self, entries, *, accept_user_password: bool = True):
        self.entries = list(entries)
        self.accept_user_password = accept_user_password
        self.bind_calls: list[dict] = []
        self.search_calls: list[dict] = []
        self.user = None
        self.password = None
        self.bound = False
        self.result = type("R", (), {"controls": {}})()

    def bind(self) -> bool:
        self.bind_calls.append({"user": self.user, "password": self.password})
        if self.user and self.user.startswith("cn=svc-iam"):
            self.bound = True
            return True
        self.bound = self.accept_user_password
        return self.accept_user_password

    def search(self, **kwargs) -> None:
        self.search_calls.append(kwargs)

    def unbind(self) -> None:
        self.bound = False


def _install_connections(monkeypatch: pytest.MonkeyPatch, connection: FakePtaConnection) -> list:
    """Patch ldap3.Connection so the scripted instance handles both binds."""
    created: list[dict] = []

    def fake_connection(server, **kwargs):
        created.append({"user": kwargs.get("user"), "password": kwargs.get("password")})
        connection.user = kwargs.get("user")
        connection.password = kwargs.get("password")
        return connection

    monkeypatch.setattr(pta_module.ldap3, "Connection", fake_connection)
    monkeypatch.setattr(pta_module.ldap3, "Server", lambda *args, **kwargs: object())
    return created


def test_build_user_filter_escapes_special_characters():
    assert build_user_filter("jdoe", "uid") == "(uid=jdoe)"
    # parentheses and wildcards must not be able to alter the filter structure
    assert build_user_filter("*)(uid=*)", "uid") == "(uid=\\2a\\29\\28uid=\\2a\\29)"
    assert build_user_filter("jon*", "sAMAccountName") == "(sAMAccountName=jon\\2a)"


async def test_pta_success_returns_identity_details(monkeypatch: pytest.MonkeyPatch):
    entry = FakeEntry(
        "cn=jdoe,ou=people,dc=corp,dc=example,dc=com",
        {"uid": ["jdoe"], "mail": ["jdoe@corp.example.com"], "cn": ["jdoe"]},
    )
    connection = FakePtaConnection([entry])
    created = _install_connections(monkeypatch, connection)

    result = await authenticate(LDAP_CFG, "iamsecret", "jdoe", "jdoepass")

    assert result.dn == "cn=jdoe,ou=people,dc=corp,dc=example,dc=com"
    assert result.email == "jdoe@corp.example.com"
    # service account used for the lookup, the user's own DN for the password check
    assert created[0]["user"] == LDAP_CFG["bind_dn"]
    assert created[1]["user"] == result.dn
    assert created[1]["password"] == "jdoepass"


async def test_pta_wrong_password_fails_generic(monkeypatch: pytest.MonkeyPatch):
    entry = FakeEntry("cn=jdoe,ou=people,dc=x", {"uid": ["jdoe"]})
    connection = FakePtaConnection([entry], accept_user_password=False)
    _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError, match="Invalid username or password"):
        await authenticate(LDAP_CFG, "iamsecret", "jdoe", "wrong")


async def test_pta_invalid_credentials_exception_fails_closed(monkeypatch: pytest.MonkeyPatch):
    """A real directory raises LDAPInvalidCredentialsResult on a bad password
    (raise_exceptions=True); that must become a generic failure, never a login."""
    from ldap3.core.exceptions import LDAPInvalidCredentialsResult

    entry = FakeEntry("cn=jdoe,ou=people,dc=x", {"uid": ["jdoe"]})
    connection = FakePtaConnection([entry])
    original_bind = connection.bind

    def bind_raising():
        connection.bind_calls.append({"user": connection.user, "password": connection.password})
        if connection.user and connection.user.startswith("cn=jdoe"):
            raise LDAPInvalidCredentialsResult("invalidCredentials")
        return original_bind()

    connection.bind = bind_raising  # type: ignore[method-assign]
    _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError, match="Invalid username or password"):
        await authenticate(LDAP_CFG, "iamsecret", "jdoe", "wrong")


async def test_pta_unknown_user_fails_generic(monkeypatch: pytest.MonkeyPatch):
    connection = FakePtaConnection([])
    _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError, match="Invalid username or password"):
        await authenticate(LDAP_CFG, "iamsecret", "ghost", "whatever")


async def test_pta_ambiguous_match_fails(monkeypatch: pytest.MonkeyPatch):
    entries = [
        FakeEntry("cn=jdoe,ou=a,dc=x", {"uid": ["jdoe"]}),
        FakeEntry("cn=jdoe,ou=b,dc=x", {"uid": ["jdoe"]}),
    ]
    connection = FakePtaConnection(entries)
    _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError, match="Invalid username or password"):
        await authenticate(LDAP_CFG, "iamsecret", "jdoe", "pw")


async def test_pta_rejects_empty_credentials(monkeypatch: pytest.MonkeyPatch):
    connection = FakePtaConnection([])
    created = _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError):
        await authenticate(LDAP_CFG, "iamsecret", "", "pw")
    with pytest.raises(PTAError):
        await authenticate(LDAP_CFG, "iamsecret", "jdoe", "")
    assert created == []


async def test_pta_uses_profile_username_attr(monkeypatch: pytest.MonkeyPatch):
    entry = FakeEntry("cn=jdoe,ou=people,dc=x", {"mail": ["jdoe@corp.example.com"]})
    connection = FakePtaConnection([entry])
    _install_connections(monkeypatch, connection)

    result = await authenticate(
        LDAP_CFG, "iamsecret", "jdoe@corp.example.com", "pw", account_attr="mail"
    )

    assert result.username == "jdoe@corp.example.com"
    assert connection.search_calls[0]["search_filter"] == "(mail=jdoe@corp.example.com)"


async def test_pta_directory_error_is_generic(monkeypatch: pytest.MonkeyPatch):
    import ldap3

    entry = FakeEntry("cn=jdoe,ou=people,dc=x", {"uid": ["jdoe"]})

    class ExplodingConnection(FakePtaConnection):
        def bind(self) -> bool:
            if self.user and self.user.startswith("cn=svc-iam"):
                raise ldap3.core.exceptions.LDAPSocketOpenError("connection refused")
            return super().bind()

    connection = ExplodingConnection([entry])
    _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError, match="Invalid username or password"):
        await authenticate(LDAP_CFG, "iamsecret", "jdoe", "pw")


async def test_pta_search_uses_base_dn_scope_and_size_limit(monkeypatch: pytest.MonkeyPatch):
    entry = FakeEntry("cn=jdoe,ou=people,dc=x", {"uid": ["jdoe"]})
    connection = FakePtaConnection([entry])
    _install_connections(monkeypatch, connection)

    await authenticate(LDAP_CFG, "iamsecret", "jdoe", "pw")

    call = connection.search_calls[0]
    assert call["search_base"] == LDAP_CFG["base_dn"]
    assert call["size_limit"] == 2
    assert "memberOf" in call["attributes"]


async def test_pta_invalid_stored_config_is_generic(monkeypatch: pytest.MonkeyPatch):
    connection = FakePtaConnection([])
    _install_connections(monkeypatch, connection)

    with pytest.raises(PTAError, match="misconfigured"):
        await authenticate({"unexpected": True}, "iamsecret", "jdoe", "pw")


@pytest_asyncio.fixture
async def ldap_source(db):
    """A persisted LDAP source plus a profile that uses it for sign-in."""
    source = DataSource(
        name="corp-directory",
        source_type="ldap",
        connector_config=LDAP_CFG,
        connector_secret="iamsecret",
        is_active=True,
    )
    db.add(source)
    await db.flush()
    profile = IdentityProfile(
        name="corp-users",
        source_id=source.id,
        priority=10,
        auth_mode="ldap",
        auth_source_id=source.id,
        pta_username_attr="uid",
        attribute_mappings=[{"source_field": "uid", "target_field": "username"}],
        is_active=True,
    )
    db.add(profile)
    await db.flush()
    return source, profile


@pytest_asyncio.fixture
async def directory_identity(db, ldap_source):
    """An identity whose profile uses directory sign-in, plus the matching app user."""
    _source, profile = ldap_source
    identity = Identity(
        identity_profile_id=profile.id,
        username="jdoe",
        display_name="Jane Doe",
        email="jdoe@corp.example.com",
    )
    db.add(identity)
    await db.flush()
    user = User(
        username="jdoe",
        email="jdoe@corp.example.com",
        password_hash="!",
        role="user",
        is_active=True,
        identity_id=identity.id,
    )
    db.add(user)
    await db.flush()
    return identity, user


async def test_resolve_auth_mode_uses_profile_auth_source(db, ldap_source, directory_identity):
    from app.services.auth_service import resolve_auth_mode

    resolution = await resolve_auth_mode(db, "jdoe")
    assert resolution.mode == "ldap"
    assert resolution.auth_source is not None
    assert resolution.auth_source.id == ldap_source[0].id
    assert resolution.profile is not None
    assert resolution.profile.pta_username_attr == "uid"


async def test_resolve_auth_mode_keeps_bootstrap_admin_local(db, ldap_source, directory_identity):
    from app.services.auth_service import resolve_auth_mode

    resolution = await resolve_auth_mode(db, "admin")
    assert resolution.mode == "local"


async def test_resolve_auth_mode_without_identity_defaults_local(db, ldap_source):
    from app.services.auth_service import resolve_auth_mode

    resolution = await resolve_auth_mode(db, "nobody")
    assert resolution.mode == "local"


async def test_resolve_auth_mode_inactive_profile_falls_back_local(
    db, ldap_source, directory_identity
):
    from app.services.auth_service import resolve_auth_mode

    _source, profile = ldap_source
    profile.is_active = False
    await db.commit()
    resolution = await resolve_auth_mode(db, "jdoe")
    assert resolution.mode == "local"


async def test_resolve_auth_mode_inactive_source_falls_back_local(
    db, ldap_source, directory_identity
):
    from app.services.auth_service import resolve_auth_mode

    source, _profile = ldap_source
    source.is_active = False
    await db.commit()
    resolution = await resolve_auth_mode(db, "jdoe")
    assert resolution.mode == "local"


async def test_resolve_auth_mode_wrong_source_type_falls_back_local(
    db, ldap_source, directory_identity
):
    from app.services.auth_service import resolve_auth_mode

    source, _profile = ldap_source
    source.source_type = "delimited_file"
    await db.commit()
    resolution = await resolve_auth_mode(db, "jdoe")
    assert resolution.mode == "local"


async def test_pta_login_rejected_by_directory_returns_401(
    client, db, ldap_source, directory_identity, monkeypatch: pytest.MonkeyPatch
):
    """A directory-rejected password must be a clean 401 + audit row, never a 500."""
    from ldap3.core.exceptions import LDAPInvalidCredentialsResult

    entry = FakeEntry("cn=jdoe,ou=people,dc=corp,dc=example,dc=com", {"uid": ["jdoe"]})
    connection = FakePtaConnection([entry])

    def bind_always_rejected():
        connection.bind_calls.append({"user": connection.user, "password": connection.password})
        if connection.user and connection.user.startswith("cn=svc-iam"):
            return True
        raise LDAPInvalidCredentialsResult("invalidCredentials")

    connection.bind = bind_always_rejected  # type: ignore[method-assign]
    _install_connections(monkeypatch, connection)
    # Release the SQLite lock the fixture session holds, so the request's own session
    # can insert the audit row.
    await db.commit()

    response = await client.post(
        "/api/auth/login", json={"username": "jdoe", "password": "wrong-password"}
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"
    audit = await db.scalar(select(AuditEntry).where(AuditEntry.action == "pta_login_failed"))
    assert audit is not None
    assert audit.details["reason"] == "directory_rejected"


async def test_pta_lockout_after_max_wrong_passwords(
    client, db, ldap_source, directory_identity, monkeypatch: pytest.MonkeyPatch
):
    """Max-login-attempts wrong directory passwords lock the identity out like a local login."""
    from ldap3.core.exceptions import LDAPInvalidCredentialsResult

    from app.core.security import clear_failed_logins
    from app.core.settings import get_settings

    entry = FakeEntry("cn=jdoe,ou=people,dc=corp,dc=example,dc=com", {"uid": ["jdoe"]})
    connection = FakePtaConnection([entry])

    def bind_rejects_users():
        if connection.user and connection.user.startswith("cn=svc-iam"):
            return True
        raise LDAPInvalidCredentialsResult("invalidCredentials")

    connection.bind = bind_rejects_users  # type: ignore[method-assign]
    _install_connections(monkeypatch, connection)
    await db.commit()
    clear_failed_logins("jdoe", "testclient")

    limit = get_settings().max_login_attempts
    for _ in range(limit):
        response = await client.post(
            "/api/auth/login", json={"username": "jdoe", "password": "wrong-password"}
        )
        assert response.status_code == 401

    # The correct password must now be refused without ever reaching the directory.
    response = await client.post(
        "/api/auth/login", json={"username": "jdoe", "password": "jdoepass"}
    )
    assert response.status_code == 423
    assert "locked" in response.json()["detail"].lower()
    clear_failed_logins("jdoe", "testclient")


async def test_ldap_source_secret_is_write_only(admin_client, db, ldap_source):
    """No LDAP API response ever carries the bind password: only `has_secret`."""
    source, _profile = ldap_source
    await db.commit()

    listed = await admin_client.get("/api/sources")
    assert listed.status_code == 200
    item = next(s for s in listed.json()["items"] if s["id"] == source.id)
    assert item["has_secret"] is True
    assert "connector_secret" not in item
    assert "iamsecret" not in listed.text

    detail = await admin_client.get(f"/api/sources/{source.id}")
    assert detail.status_code == 200
    assert "iamsecret" not in detail.text
