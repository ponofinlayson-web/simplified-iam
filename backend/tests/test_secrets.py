"""Secrets encryption at rest: round trips, AAD binding, wrong-key errors, legacy and rotation."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.core import secrets as secrets_module
from app.core.secrets import (
    PREFIX,
    SecretsKeyError,
    decrypt_or_plain,
    encrypt,
    is_encrypted,
    reencrypt_plaintext,
    rotate_all,
)


def _key(material: str) -> bytes:
    return secrets_module.derive_key(material)


CTX = "data_sources:connector_secret"
OTHER = "email_settings:secret"


def test_round_trip() -> None:
    key = _key("a-strong-secret-key-material")
    ciphertext = encrypt("super-secret-value", CTX, key=key)
    assert ciphertext.startswith(PREFIX)
    assert decrypt_or_plain(ciphertext, CTX, key=key) == "super-secret-value"


def test_ciphertext_is_not_reversible_without_key() -> None:
    ciphertext = encrypt("super-secret-value", CTX, key=_key("key-one"))
    assert "super-secret-value" not in ciphertext


def test_aad_binding_prevents_moving_between_columns() -> None:
    key = _key("a-strong-secret-key-material")
    ciphertext = encrypt("value", CTX, key=key)
    with pytest.raises(SecretsKeyError):
        decrypt_or_plain(ciphertext, OTHER, key=key)


def test_wrong_key_raises_actionable_error() -> None:
    ciphertext = encrypt("value", CTX, key=_key("old-key"))
    with pytest.raises(SecretsKeyError, match="app.rotate_secret_key"):
        decrypt_or_plain(ciphertext, CTX, key=_key("new-key"))


def test_legacy_plaintext_reads_as_itself() -> None:
    assert decrypt_or_plain("legacy-plaintext", CTX, key=_key("anything")) == "legacy-plaintext"


def test_empty_and_none_pass_through() -> None:
    key = _key("a-strong-secret-key-material")
    assert encrypt("", CTX, key=key) == ""
    assert encrypt(None, CTX, key=key) is None
    assert decrypt_or_plain(None, CTX, key=key) is None


async def _insert_source(db, secret: str) -> None:  # noqa: ANN001
    """Insert a data_sources row with the non-null columns a raw INSERT must supply."""
    await db.execute(
        text(
            "INSERT INTO data_sources (name, source_type, is_authoritative, is_active, "
            "connector_config, account_schema, correlation_config, delete_guard_percent, "
            "connector_secret) "
            "VALUES ('s', 'web_api', FALSE, TRUE, '{}', '[]', '[]', 10, :secret)"
        ),
        {"secret": secret},
    )


async def test_sweep_reencrypts_once(db) -> None:
    await _insert_source(db, "legacy-secret")
    await db.commit()
    first = await reencrypt_plaintext(db)
    assert first == 1
    await db.commit()
    stored = await db.scalar(text("SELECT connector_secret FROM data_sources"))
    assert stored.startswith(PREFIX)
    assert "legacy-secret" not in stored
    # A second sweep has nothing left to rewrite.
    assert await reencrypt_plaintext(db) == 0


async def test_rotation_round_trip(db) -> None:
    old_key = _key("old-key-material")
    new_key = _key("new-key-material")
    ciphertext = encrypt("rotate-me", CTX, key=old_key)
    await _insert_source(db, ciphertext)
    await db.commit()
    assert await rotate_all(db, old_key=old_key, new_key=new_key) == 1
    await db.commit()
    stored = await db.scalar(text("SELECT connector_secret FROM data_sources"))
    assert decrypt_or_plain(stored, CTX, key=new_key) == "rotate-me"


def test_is_encrypted_detects_prefix() -> None:
    assert is_encrypted(f"{PREFIX}abc") is True
    assert is_encrypted("plain") is False
    assert is_encrypted(None) is False


async def test_no_secret_value_leaks_to_api(
    admin_client: AsyncClient, db, file_source_payload: dict
) -> None:
    """The connector secret never appears in a create/list/get response or the audit trail."""
    secret = "web-api-secret-value-should-not-leak"
    created = await admin_client.post(
        "/api/sources",
        json={**file_source_payload, "connector_secret": secret},
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    assert secret not in created.text

    listed = await admin_client.get("/api/sources")
    assert secret not in listed.text

    detail = await admin_client.get(f"/api/sources/{source_id}")
    assert secret not in detail.text

    # The stored value is ciphertext, and the write is audited without the value.
    stored = await db.scalar(
        text("SELECT connector_secret FROM data_sources WHERE id = :i"), {"i": source_id}
    )
    assert secret not in stored
    assert stored.startswith(PREFIX)

    audit = await admin_client.get("/api/audit")
    assert secret not in audit.text
