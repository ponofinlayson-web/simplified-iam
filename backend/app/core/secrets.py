"""Secret-column encryption at rest (AES-256-GCM, column-bound AAD).

The one helper for every secret-bearing column: ``encrypt`` / ``decrypt_or_plain``. Model
columns that hold secrets use :class:`EncryptedText`, which routes every read and write through
those two functions, so a value is encrypted on the way to the database and decrypted (or left
as legacy plaintext) on the way back.

Format: ``enc:v1:<b64 nonce>:<b64 ciphertext>``, where the AES key is SHA-256 of
``SIA_SECRET_KEY`` or, when that is unset outside production, an install-generated key stored
0600 in ``<data dir>/secret.key``. The AAD is the ``table:column`` context, so a ciphertext
cannot be moved between columns without failing decryption.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import logging
import os
import secrets as _secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Text, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import TypeDecorator

from app.core.settings import get_settings

logger = logging.getLogger("simplified-iam.secrets")

PREFIX = "enc:v1:"
NONCE_BYTES = 12

# (table, column, primary-key column) for every encrypted column. The startup sweep and the
# rotation tool walk this list; adding a column here requires only that its model uses
# ``EncryptedText`` with the matching ``table:column`` context.
ENCRYPTED_COLUMNS = (
    ("data_sources", "connector_secret", "id"),
    ("email_settings", "secret", "id"),
    ("email_settings", "oauth2_client_secret", "id"),
    ("auth_settings", "entra_client_secret", "id"),
    ("webhooks", "secret", "id"),
    ("itsm_configs", "credential", "id"),
    ("ingestion_connectors", "credential", "id"),
)


class SecretsKeyError(RuntimeError):
    """A stored ciphertext cannot be decrypted with the current key."""


def derive_key(material: str) -> bytes:
    """SHA-256 of the key material (the AES-256 key)."""
    return hashlib.sha256(material.encode("utf-8")).digest()


def _explicit_key() -> str | None:
    raw = os.environ.get("SIA_SECRET_KEY", "")
    return raw.strip() or None


def _key_material() -> str:
    """The key material: an explicit ``SIA_SECRET_KEY`` or the install key file."""
    explicit = _explicit_key()
    if explicit:
        if len(explicit) < 32:
            logger.warning("SIA_SECRET_KEY is shorter than 32 characters; consider a stronger key")
        return explicit
    path = get_settings().data_dir / "secret.key"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    material = _secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(material, encoding="utf-8")
    # Best-effort on filesystems without chmod.
    with contextlib.suppress(OSError):  # pragma: no cover
        os.chmod(path, 0o600)
    logger.info("Generated an install secret key at %s", path)
    return material


def key_source() -> str:
    """Where the active key material comes from (shown on the Settings page, never the value)."""
    if _explicit_key():
        return "environment"
    path = get_settings().data_dir / "secret.key"
    if path.exists():
        return "install-file"
    return "generated"


def current_key() -> bytes:
    """The active AES key (SHA-256 of the resolved key material)."""
    return derive_key(_key_material())


def is_encrypted(value: str | None) -> bool:
    """True when a stored value already carries the ``enc:v1:`` prefix."""
    return bool(value) and value.startswith(PREFIX)


def encrypt(value: str | None, context: str, *, key: bytes | None = None) -> str | None:
    """Encrypt ``value`` with AES-256-GCM, bound to ``context`` as the AAD."""
    if not value:
        return value
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(key or current_key()).encrypt(
        nonce, value.encode("utf-8"), context.encode("utf-8")
    )
    return (
        PREFIX
        + base64.urlsafe_b64encode(nonce).decode("ascii")
        + ":"
        + base64.urlsafe_b64encode(ciphertext).decode("ascii")
    )


def decrypt_or_plain(value: str | None, context: str, *, key: bytes | None = None) -> str | None:
    """Decrypt ``value``; a legacy plaintext value (no prefix) is returned unchanged."""
    if not value:
        return value
    if not value.startswith(PREFIX):
        return value
    try:
        nonce_b64, ct_b64 = value[len(PREFIX) :].split(":", 1)
        nonce = base64.urlsafe_b64decode(nonce_b64.encode("ascii"))
        ciphertext = base64.urlsafe_b64decode(ct_b64.encode("ascii"))
        plaintext = AESGCM(key or current_key()).decrypt(nonce, ciphertext, context.encode("utf-8"))
        return plaintext.decode("utf-8")
    except (InvalidTag, ValueError, binascii.Error) as exc:
        raise SecretsKeyError(
            f"Cannot decrypt {context}: the stored value was encrypted with a different key. "
            "Set SIA_OLD_SECRET_KEY to the previous SIA_SECRET_KEY and run "
            "`python -m app.rotate_secret_key`, then restore the new key."
        ) from exc


class EncryptedText(TypeDecorator):
    """A ``Text`` column whose values are encrypted on write and decrypted on read."""

    impl = Text
    cache_ok = True

    def __init__(self, context: str):
        super().__init__()
        self.context = context

    def process_bind_param(self, value, dialect):  # noqa: ANN001, ARG002
        if value is None:
            return None
        return encrypt(value, self.context)

    def process_result_value(self, value, dialect):  # noqa: ANN001, ARG002
        if value is None:
            return None
        return decrypt_or_plain(value, self.context)

    def copy(self, **kw):  # noqa: ANN003
        return EncryptedText(self.context)


def _column_context(table: str, column: str) -> str:
    return f"{table}:{column}"


async def reencrypt_plaintext(db: AsyncSession) -> int:
    """Re-encrypt legacy plaintext rows in place; return the number of rows rewritten."""
    total = 0
    for table, column, pk in ENCRYPTED_COLUMNS:
        context = _column_context(table, column)
        rows = (
            await db.execute(text(f"SELECT {pk}, {column} FROM {table} WHERE {column} IS NOT NULL"))
        ).all()
        for pk_value, value in rows:
            if not value or value.startswith(PREFIX):
                continue
            encrypted = encrypt(value, context)
            await db.execute(
                text(f"UPDATE {table} SET {column} = :enc WHERE {pk} = :pk_value"),
                {"enc": encrypted, "pk_value": pk_value},
            )
            total += 1
    return total


async def plaintext_secret_count(db: AsyncSession) -> int:
    """Count stored secret values that are still plaintext (readiness check)."""
    total = 0
    for table, column, _pk in ENCRYPTED_COLUMNS:
        count = await db.scalar(
            text(
                f"SELECT COUNT(*) FROM {table} WHERE {column} IS NOT NULL "
                f"AND {column} NOT LIKE :prefix"
            ),
            {"prefix": f"{PREFIX}%"},
        )
        total += int(count or 0)
    return total


async def rotate_all(db: AsyncSession, *, old_key: bytes, new_key: bytes) -> int:
    """Decrypt every encrypted value with ``old_key`` and re-encrypt with ``new_key``."""
    total = 0
    for table, column, pk in ENCRYPTED_COLUMNS:
        context = _column_context(table, column)
        rows = (
            await db.execute(text(f"SELECT {pk}, {column} FROM {table} WHERE {column} IS NOT NULL"))
        ).all()
        for pk_value, value in rows:
            if not value:
                continue
            plaintext = decrypt_or_plain(value, context, key=old_key)
            reencrypted = encrypt(plaintext, context, key=new_key)
            await db.execute(
                text(f"UPDATE {table} SET {column} = :enc WHERE {pk} = :pk_value"),
                {"enc": reencrypted, "pk_value": pk_value},
            )
            total += 1
    return total
