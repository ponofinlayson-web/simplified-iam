"""Environment parsing for ``SIA_*`` settings as passed by docker compose and a copied .env."""

from __future__ import annotations

import pytest

from app.core.settings import DEFAULT_SECRET, Settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", []),
        ("http://a, http://b", ["http://a", "http://b"]),
        ('["http://x", "http://y"]', ["http://x", "http://y"]),
    ],
)
def test_list_settings_accept_env_shapes(
    raw: str, expected: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compose passes empty/CSV/JSON values for list settings; all must parse."""
    monkeypatch.setenv("SIA_CORS_ORIGINS", raw)
    assert Settings().cors_origins == expected


def test_trusted_hosts_accepts_csv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Trusted hosts use the same parsing as CORS origins."""
    monkeypatch.setenv("SIA_TRUSTED_HOSTS", "iam.example.com, iam.internal")
    assert Settings().trusted_hosts == ["iam.example.com", "iam.internal"]


def test_blank_secret_env_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty SIA_SECRET_KEY (from a copied .env) must not produce an unusable JWT key."""
    monkeypatch.setenv("SIA_SECRET_KEY", "")
    assert Settings().secret_key == DEFAULT_SECRET


def test_blank_bootstrap_password_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty SIA_BOOTSTRAP_ADMIN_PASSWORD means "not configured", not an empty password."""
    monkeypatch.setenv("SIA_BOOTSTRAP_ADMIN_PASSWORD", "")
    assert Settings().bootstrap_admin_password is None


def test_non_empty_secret_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real secret is never replaced by the default."""
    monkeypatch.setenv("SIA_SECRET_KEY", "a-real-secret-value")
    assert Settings().secret_key == "a-real-secret-value"


def test_env_prefix_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    """``SIA_ENV`` must set the environment (regression: an explicit alias bypassed the prefix)."""
    monkeypatch.setenv("SIA_ENV", "production")
    assert Settings().env == "production"
    assert Settings().is_production is True


def test_dev_never_fails_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Development accepts the default secret and no bootstrap password."""
    monkeypatch.setenv("SIA_ENV", "dev")
    Settings().validate_secrets()


def test_production_rejects_default_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production must not start with the well-known dev secret."""
    monkeypatch.setenv("SIA_ENV", "production")
    monkeypatch.setenv("SIA_SECRET_KEY", "")
    monkeypatch.setenv("SIA_BOOTSTRAP_ADMIN_PASSWORD", "a-strong-password")
    with pytest.raises(RuntimeError, match="SIA_SECRET_KEY"):
        Settings().validate_secrets(admin_exists=True)


def test_production_requires_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production needs a bootstrap password unless an admin already exists."""
    monkeypatch.setenv("SIA_ENV", "production")
    monkeypatch.setenv("SIA_SECRET_KEY", "a-strong-random-secret")
    monkeypatch.setenv("SIA_BOOTSTRAP_ADMIN_PASSWORD", "")
    with pytest.raises(RuntimeError, match="SIA_BOOTSTRAP_ADMIN_PASSWORD"):
        Settings().validate_secrets(admin_exists=False)
    Settings().validate_secrets(admin_exists=True)
