"""Role catalog: shipped data, privileged vectors, pattern engine, loader, linker, effects."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import Base, create_engine_for
from app.models.audit import AuditEntry
from app.models.catalog import (
    CatalogRole,
    CatalogRoleOverride,
    CatalogSettings,
    CatalogVendor,
    EntitlementCatalogLink,
)
from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.models.sync import SyncRun
from app.schemas.catalog import (
    ROLE_CATEGORIES,
    CatalogRoleData,
    CatalogVendorData,
    effective_privileged,
)
from app.services.catalog.effects import link_entitlement, unlink_entitlement
from app.services.catalog.linker import apply_auto_links, candidates_for, normalise
from app.services.catalog.loader import (
    ensure_seeded,
    flag_for,
    load_vendor_documents,
    reload_catalog,
    vendor_files,
)
from app.services.catalog.privilege import _compile, detail_for, sensitive_actions

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "data" / "role_catalog"


def _vendor(code: str) -> dict:
    return json.loads((DATA_DIR / f"{code}.json").read_text(encoding="utf-8"))


def _role(code: str, name: str) -> dict:
    for role in _vendor(code)["roles"]:
        if role["name"] == name:
            return role
    raise AssertionError(f"{name!r} not in {code}")


# ---------------------------------------------------------------------------------------------
# 1. Shipped data
# ---------------------------------------------------------------------------------------------


NEW_VENDORS = ("atlassian", "gitlab", "datadog", "zendesk", "aws")
# Oracle is a parallel track (Phase F3): shipped disabled-by-default like the F2 vendors.
ORACLE_VENDORS = ("oracle-oic", "oracle-epm", "oracle-oci", "oracle-fusion")
# Enterprise SaaS vendors (parallel track, Phase F4): shipped disabled-by-default.
SAAS_VENDORS = (
    "salesforce",
    "servicenow",
    "snowflake",
    "mongodb-atlas",
    "confluent-cloud",
    "databricks",
    "cloudflare",
    "hubspot",
    "zoom",
    "workday",
)
ALL_VENDORS = (
    "microsoft-entra-id",
    "google-workspace",
    "okta",
    "github",
    "slack",
    *NEW_VENDORS,
    *ORACLE_VENDORS,
    *SAAS_VENDORS,
)


def test_every_file_validates() -> None:
    """Every shipped vendor file parses against the Pydantic contract; exactly the known set."""
    files = [path for path in DATA_DIR.glob("*.json") if path.name != "sensitive-actions.json"]
    assert len(files) == len(ALL_VENDORS)
    for path in files:
        data = CatalogVendorData.model_validate(json.loads(path.read_text(encoding="utf-8")))
        assert data.code == path.stem
    assert {path.stem for path in files} == set(ALL_VENDORS)


def test_enabled_by_default_matches_phase() -> None:
    """The five Phase F vendors ship enabled; the F2, Oracle and SaaS vendors ship disabled."""
    for code in ALL_VENDORS:
        data = _vendor(code)
        expected = (
            code not in NEW_VENDORS and code not in ORACLE_VENDORS and code not in SAAS_VENDORS
        )
        assert data.get("enabled_by_default", True) is expected, code


def test_new_vendors_have_at_least_three_roles_and_evidence() -> None:
    """Each F2/Oracle/SaaS vendor: >= 3 roles, summaries of <= 2 sentences, explainable flags."""
    for code in (*NEW_VENDORS, *ORACLE_VENDORS, *SAAS_VENDORS):
        data = _vendor(code)
        assert len(data["roles"]) >= 3, code
        assert data["description_license"] == "summary", code
        assert data["docs_url"].startswith("https://"), code
        assert data["reviewed_at"], code
        for role in data["roles"]:
            assert role["description"].strip(), (code, role["key"])
            sentences = [s for s in role["description"].replace("!", ".").split(".") if s.strip()]
            assert len(sentences) <= 2, (code, role["name"], sentences)
            assert role["source_url"].startswith("https://"), (code, role["key"])
            assert role["category"] in ROLE_CATEGORIES, (code, role["key"], role["category"])
            assert role["tier"] in ("owner", "admin", "member", "other"), (code, role["key"])
            if role["privileged"]:
                assert role["privileged_basis"] == "vendor_marked", (code, role["key"])
                assert role["privileged_detail"] and role["privileged_detail"].strip(), (
                    code,
                    role["key"],
                )
            else:
                assert role["privileged"] is False, (code, role["key"])


def test_loader_discovers_a_file_dropped_into_a_directory(tmp_path: Path) -> None:
    """Adding a vendor is adding a file: the loader discovers it, no hard-coded list."""
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    (tmp_path / "sensitive-actions.json").write_text("{}", encoding="utf-8")
    (tmp_path / "zeta.json").write_text("{}", encoding="utf-8")
    (tmp_path / "alpha.json").write_text("{}", encoding="utf-8")
    # Sorted by file name, JSON only, the rule set excluded.
    assert [path.name for path in vendor_files(tmp_path)] == ["alpha.json", "zeta.json"]

    sample = {
        "schema_version": 1,
        "code": "acme",
        "vendor": "Acme",
        "product": "Acme Suite",
        "docs_url": "https://docs.example.test/acme/roles",
        "description_license": "summary",
        "reviewed_at": "2026-12-25",
        "enabled_by_default": False,
        "roles": [
            {
                "key": "admin",
                "name": "Admin",
                "description": "Manages everything.",
                "privileged": True,
                "privileged_basis": "vendor_marked",
                "privileged_detail": "The vendor calls the role administrative.",
                "source_url": "https://docs.example.test/acme/roles#admin",
            }
        ],
    }
    (tmp_path / "acme.json").write_text(json.dumps(sample), encoding="utf-8")
    for name in ("alpha.json", "zeta.json"):
        (tmp_path / name).unlink()
    documents = load_vendor_documents(tmp_path)
    assert [document.code for document in documents] == ["acme"]
    assert documents[0].enabled_by_default is False

    # A file without the field takes the additive default (``true``).
    del sample["enabled_by_default"]
    (tmp_path / "acme.json").write_text(json.dumps(sample), encoding="utf-8")
    assert load_vendor_documents(tmp_path)[0].enabled_by_default is True


def test_entra_has_at_least_140_roles_with_complete_text() -> None:
    data = _vendor("microsoft-entra-id")
    assert len(data["roles"]) >= 140
    assert data["description_license"] == "cc-by-4.0"
    for role in data["roles"]:
        assert len(role["description"].strip()) > 20, role["name"]
        assert role["source_url"].startswith(data["docs_url"])
        # Entra leaves the decision to the rule set (null), except the curated set.
        if role["privileged_basis"] == "curated":
            assert role["privileged"] is True and role["rationale"]
        else:
            assert role["privileged"] is None and role["privileged_basis"] is None
        if (role["attributes"] or {}).get("role_template_id"):
            assert len(role["attributes"]["role_template_id"]) == 36


def test_other_vendors_have_at_least_five_roles() -> None:
    for code in ("google-workspace", "okta", "github", "slack"):
        data = _vendor(code)
        assert len(data["roles"]) >= 5, code
        assert data["description_license"] in {"cc-by-4.0", "summary"}
        if data["description_license"] == "cc-by-4.0":
            assert data["license_note"].strip()
        for role in data["roles"]:
            if data["description_license"] == "summary":
                sentences = [
                    s for s in role["description"].replace("!", ".").split(".") if s.strip()
                ]
                assert len(sentences) <= 2, (code, role["name"])
            assert role["source_url"].startswith("https://")


def test_no_duplicate_keys() -> None:
    for code in ALL_VENDORS:
        keys = [role["key"] for role in _vendor(code)["roles"]]
        assert len(keys) == len(set(keys)), code


def test_github_includes_org_and_repository_roles() -> None:
    scopes = {role["attributes"].get("scope") for role in _vendor("github")["roles"]}
    assert {"repository", "organization"} <= scopes


def test_curated_set_is_small_and_justified() -> None:
    curated = [
        r for r in _vendor("microsoft-entra-id")["roles"] if r["privileged_basis"] == "curated"
    ]
    assert 0 < len(curated) <= 10
    for role in curated:
        assert role["rationale"] and role["rationale"] in role["description"], role["name"]


def test_validation_rejects_bad_files() -> None:
    base = {
        "schema_version": 1,
        "code": "x",
        "vendor": "X",
        "product": "P",
        "docs_url": "https://x",
        "description_license": "summary",
        "reviewed_at": "2026-01-01",
    }
    with pytest.raises(ValidationError):  # empty description
        CatalogVendorData.model_validate(
            base
            | {"roles": [{"key": "a", "name": "A", "description": "", "source_url": "https://x"}]}
        )
    with pytest.raises(ValidationError):  # bad source_url
        CatalogVendorData.model_validate(
            base | {"roles": [{"key": "a", "name": "A", "description": "d", "source_url": "nope"}]}
        )
    with pytest.raises(ValidationError):  # curated without rationale
        CatalogRoleData(
            key="a",
            name="A",
            description="d",
            source_url="https://x",
            privileged=True,
            privileged_basis="curated",
            rationale=None,
        )
    with pytest.raises(ValidationError):  # duplicate keys
        CatalogVendorData.model_validate(
            base
            | {
                "roles": [
                    {"key": "a", "name": "A", "description": "d", "source_url": "https://x"},
                    {"key": "a", "name": "B", "description": "d", "source_url": "https://x"},
                ]
            }
        )
    with pytest.raises(ValidationError):  # cc-by without a licence note
        CatalogVendorData.model_validate(base | {"description_license": "cc-by-4.0", "roles": []})


# ---------------------------------------------------------------------------------------------
# 2. Privileged flag explainable
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Global Administrator", True),
        ("Privileged Role Administrator", True),
        ("User Administrator", True),
        ("Password Administrator", True),
        ("Helpdesk Administrator", True),
        ("Application Administrator", True),
        ("Cloud Application Administrator", True),
        ("Global Reader", False),
        ("Reports Reader", False),
        ("Message Center Reader", False),
        ("Directory Readers", False),
        ("Guest Inviter", False),
        ("License Administrator", False),
    ],
)
def test_privilege_vectors(name: str, expected: bool) -> None:
    """The brief's vectors: the rule set decides the flag *and* the basis for Entra roles."""
    role = CatalogRoleData.model_validate(_role("microsoft-entra-id", name))
    assert role.privileged is None  # the file leaves the decision to the rule set
    matched = sensitive_actions(role.actions)
    assert bool(matched) is expected, (name, matched[:3])
    privileged, basis, detail = flag_for(role)
    assert privileged is expected, (name, basis, detail)
    if expected:
        assert basis in {"sensitive_action", "curated"}
        assert detail
    else:
        assert basis is None
        assert detail is None


def test_curated_vectors() -> None:
    """A curated role is flagged by its vendor sentence, not by a directory action."""
    for name in ("Exchange Administrator", "Intune Administrator", "Teams Administrator"):
        role = CatalogRoleData.model_validate(_role("microsoft-entra-id", name))
        privileged, basis, detail = flag_for(role)
        assert (privileged, basis) == (True, "curated"), name
        assert role.rationale and role.rationale in role.description


def test_vectors_have_explainable_basis() -> None:
    for name in ("Global Administrator", "User Administrator"):
        role = CatalogRoleData.model_validate(_role("microsoft-entra-id", name))
        privileged, basis, detail = flag_for(role)
        assert (privileged, basis) == (True, "sensitive_action")
        assert detail is not None and "matched: microsoft.directory/" in detail
    reader = CatalogRoleData.model_validate(_role("microsoft-entra-id", "Global Reader"))
    assert reader.attributes["vendor_marked_privileged"] is True
    assert flag_for(reader) == (False, None, None)


def test_pattern_engine_include_exclude() -> None:
    pat = _compile("microsoft.directory/roleManagement/**")
    assert pat.match("microsoft.directory/roleManagement/policies")
    assert pat.match("microsoft.directory/roleManagement/policies/assign")
    assert not pat.match("microsoft.directory/roleManagementOther")
    star = _compile("microsoft.directory/users/*/password/update")
    assert star.match("microsoft.directory/users/basic/password/update")
    assert not star.match("microsoft.directory/users/a/b/password/update")
    assert not star.match("microsoft.directory/users/basic/update")
    double = _compile("microsoft.directory/**/read")
    assert double.match("microsoft.directory/a/b/read")
    assert double.match("microsoft.directory/read")
    excluded = sensitive_actions(
        [
            "microsoft.directory/roleManagement/policies/read",
            "microsoft.directory/roleManagement/policies/update",
            "microsoft.directory/users/password/update",
            "microsoft.azure/a/b",
            "microsoft.directory/bitlockerKeys/key/read",
        ]
    )
    assert excluded == [
        "microsoft.directory/roleManagement/policies/update",
        "microsoft.directory/users/password/update",
    ]


def test_detail_for_lists_matched_actions() -> None:
    text = detail_for([f"microsoft.directory/roleManagement/p{i}/update" for i in range(7)])
    assert text is not None and text.startswith("matched: ")
    assert text is not None and "+2 more" in text


# ---------------------------------------------------------------------------------------------
# 3. Loader
# ---------------------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def catalog_engine(tmp_path: Path):
    engine = create_engine_for(f"sqlite+aiosqlite:///{tmp_path / 'catalog.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def catalog_db(catalog_engine) -> AsyncIterator[AsyncSession]:
    async with async_sessionmaker(
        catalog_engine, expire_on_commit=False, class_=AsyncSession
    )() as db:
        yield db
        await db.rollback()


async def test_loader_is_idempotent(catalog_db: AsyncSession) -> None:
    first = await ensure_seeded(catalog_db)
    assert first.created == 379
    count1 = await catalog_db.scalar(select(func.count()).select_from(CatalogRole))
    await catalog_db.commit()
    assert await ensure_seeded(catalog_db) is None  # already seeded: no-op
    second = await reload_catalog(catalog_db)
    assert (second.created, second.updated, second.retired) == (0, 0, 0)
    assert second.unchanged == count1
    count2 = await catalog_db.scalar(select(func.count()).select_from(CatalogRole))
    assert count1 == count2 == 379
    assert await catalog_db.scalar(select(func.count()).select_from(CatalogVendor)) == 24
    # ``role_count`` counts enabled vendors' active roles only (F2 + Oracle + SaaS are off).
    assert second.role_count == 215


async def test_loader_retires_missing_roles_and_keeps_links(catalog_db: AsyncSession) -> None:
    """A role that disappears from the data is retired, never deleted; links survive."""
    await ensure_seeded(catalog_db)
    role = await catalog_db.scalar(
        select(CatalogRole).where(CatalogRole.name == "Global Administrator")
    )
    assert role is not None
    source = DataSource(name="Entra", source_type="entra", connector_config={})
    catalog_db.add(source)
    await catalog_db.flush()
    entitlement = Entitlement(
        source_id=source.id, name="Global Administrator", entitlement_type="role"
    )
    catalog_db.add(entitlement)
    await catalog_db.flush()
    await link_entitlement(
        catalog_db, entitlement, role, method="manual", actor="admin", audit=False
    )
    await catalog_db.commit()

    path = DATA_DIR / "slack.json"
    original = path.read_text(encoding="utf-8")
    trimmed = json.loads(original)
    removed_key = trimmed["roles"][-1]["key"]
    trimmed["roles"] = trimmed["roles"][:-1]
    path.write_text(json.dumps(trimmed), encoding="utf-8")
    try:
        result = await reload_catalog(catalog_db)
        await catalog_db.commit()
    finally:
        path.write_text(original, encoding="utf-8")
    assert result.retired == 1
    gone = await catalog_db.scalar(select(CatalogRole).where(CatalogRole.key == removed_key))
    assert gone is not None and gone.retired_at is not None
    link = await catalog_db.get(EntitlementCatalogLink, entitlement.id)
    assert link is not None and link.catalog_role_id == role.id
    # Re-running with the original file brings the role back from retirement.
    restored = await reload_catalog(catalog_db)
    await catalog_db.commit()
    assert restored.updated >= 1
    back = await catalog_db.scalar(select(CatalogRole).where(CatalogRole.key == removed_key))
    assert back is not None and back.retired_at is None


# ---------------------------------------------------------------------------------------------
# 4. Linker rules and effects
# ---------------------------------------------------------------------------------------------


async def _source(db: AsyncSession, source_type: str) -> DataSource:
    await ensure_seeded(db)
    source = DataSource(name=f"{source_type}-src", source_type=source_type, connector_config={})
    db.add(source)
    await db.flush()
    return source


def test_normalise() -> None:
    assert normalise("Global  Administrator") == "global-administrator"
    assert normalise("Global_Administrator") == "global-administrator"
    assert normalise("global administrator") == "global-administrator"


async def test_linker_catalog_key_wins(catalog_db: AsyncSession) -> None:
    source = await _source(catalog_db, "ldap")
    entitlement = Entitlement(
        source_id=source.id,
        name="Whatever",
        entitlement_type="group",
        attributes={"catalog_key": "microsoft-entra-id/62e90394-69f5-4237-9190-012177145e10"},
    )
    catalog_db.add(entitlement)
    await catalog_db.flush()
    cands = await candidates_for(catalog_db, entitlement, source)
    assert cands[0].method == "catalog_key" and cands[0].confidence == 1.0
    assert cands[0].role.name == "Global Administrator"


async def test_linker_exact_name_with_vendor_preference(catalog_db: AsyncSession) -> None:
    source = await _source(catalog_db, "entra")
    entitlement = Entitlement(
        source_id=source.id, name="Global Administrator", entitlement_type="role"
    )
    catalog_db.add(entitlement)
    await catalog_db.flush()
    cands = await candidates_for(catalog_db, entitlement, source)
    assert cands[0].method == "exact_name" and cands[0].confidence == 1.0
    assert cands[0].role.vendor_code == "microsoft-entra-id"
    # The same name on an LDAP source without a pattern yields no candidate (no vendor preference).
    ldap = await _source(catalog_db, "ldap")
    plain = Entitlement(source_id=ldap.id, name="Global Administrator", entitlement_type="group")
    catalog_db.add(plain)
    await catalog_db.flush()
    assert await candidates_for(catalog_db, plain, ldap) == []


async def test_linker_pattern_is_suggestion_only(catalog_db: AsyncSession) -> None:
    source = await _source(catalog_db, "ldap")
    settings = await catalog_db.get(CatalogSettings, 1)
    assert settings is not None
    settings.naming_patterns = {"ldap": [r"^(?i)(?:AAD|Entra)[-_ .](.+)$"]}
    await catalog_db.flush()
    entitlement = Entitlement(
        source_id=source.id, name="AAD-Global Administrator", entitlement_type="group"
    )
    catalog_db.add(entitlement)
    await catalog_db.flush()
    cands = await candidates_for(catalog_db, entitlement, source)
    pattern_cands = [c for c in cands if c.method == "pattern"]
    assert pattern_cands and pattern_cands[0].confidence == 0.6
    stats = await apply_auto_links(
        catalog_db, source=source, dry_run=False, actor="admin", audit=False
    )
    assert stats == {"linked": 0, "flagged": 0, "suggested": 1}
    link = await catalog_db.get(EntitlementCatalogLink, entitlement.id)
    assert link is not None and link.link_method == "pattern"
    assert entitlement.is_privileged is False  # a suggestion never applies effects
    assert "catalog_role_key" not in (entitlement.attributes or {})
    await unlink_entitlement(catalog_db, entitlement, actor="admin", audit=False)
    link = await catalog_db.get(EntitlementCatalogLink, entitlement.id)
    assert link is not None and link.dismissed is True
    stats = await apply_auto_links(
        catalog_db, source=source, dry_run=True, actor="admin", audit=False
    )
    assert stats["suggested"] == 0  # dismissed: it does not come back


async def test_linker_auto_apply_links_exact_and_key(catalog_db: AsyncSession) -> None:
    source = await _source(catalog_db, "entra")
    a = Entitlement(source_id=source.id, name="User Administrator", entitlement_type="role")
    b = Entitlement(
        source_id=source.id,
        name="Group X",
        entitlement_type="group",
        attributes={"catalog_key": "microsoft-entra-id/fe930be7-5e62-47db-91af-98c3a49a38b1"},
    )
    catalog_db.add_all([a, b])
    await catalog_db.flush()
    stats = await apply_auto_links(
        catalog_db, source=source, dry_run=False, actor="admin", audit=False
    )
    assert stats == {"linked": 2, "flagged": 2, "suggested": 0}
    assert a.is_privileged and b.is_privileged
    assert (
        a.attributes["catalog_role_key"]
        == "microsoft-entra-id/fe930be7-5e62-47db-91af-98c3a49a38b1"
    )
    # Second run: nothing new, existing links are kept.
    again = await apply_auto_links(
        catalog_db, source=source, dry_run=False, actor="admin", audit=False
    )
    assert again["linked"] == 0


async def test_effects_never_downgrade_and_fill_only_empty(catalog_db: AsyncSession) -> None:
    source = await _source(catalog_db, "entra")
    privileged_already = Entitlement(
        source_id=source.id, name="Reports Reader", entitlement_type="role", is_privileged=True
    )
    has_description = Entitlement(
        source_id=source.id, name="Reports Reader 2", entitlement_type="role", description="Mine"
    )
    empty = Entitlement(source_id=source.id, name="G", entitlement_type="role")
    catalog_db.add_all([privileged_already, has_description, empty])
    await catalog_db.flush()
    role = await catalog_db.scalar(select(CatalogRole).where(CatalogRole.name == "Reports Reader"))
    assert role is not None and role.privileged is False
    for item in (privileged_already, has_description, empty):
        await link_entitlement(catalog_db, item, role, actor="admin", audit=False)
    assert privileged_already.is_privileged is True  # never downgrade
    assert has_description.description == "Mine"  # only when empty
    assert empty.description is not None and empty.description.startswith("Per Microsoft Entra ID:")
    assert role.source_url in (empty.description or "")


async def test_override_respected_in_effective_flag(catalog_db: AsyncSession) -> None:
    await ensure_seeded(catalog_db)
    role = await catalog_db.scalar(select(CatalogRole).where(CatalogRole.name == "Global Reader"))
    assert role is not None and effective_privileged(role) is False
    catalog_db.add(
        CatalogRoleOverride(catalog_role_id=role.id, privileged=True, updated_by="admin")
    )
    await catalog_db.flush()
    loaded = await catalog_db.scalar(
        select(CatalogRole)
        .where(CatalogRole.id == role.id)
        .execution_options(populate_existing=True)
    )
    assert loaded is not None and loaded.override is not None
    assert effective_privileged(loaded) is True
    assert loaded.privileged is False  # shipped data untouched
    loaded.override.privileged = None
    await catalog_db.flush()
    assert effective_privileged(loaded) is False


async def test_sync_privileged_setting_can_be_off(catalog_db: AsyncSession) -> None:
    """With sync_privileged off the link is made but the flag is not raised."""
    from app.services.catalog.effects import apply_to_source

    source = await _source(catalog_db, "entra")
    settings = await catalog_db.get(CatalogSettings, 1)
    assert settings is not None
    settings.sync_privileged = False
    entitlement = Entitlement(
        source_id=source.id, name="User Administrator", entitlement_type="role"
    )
    catalog_db.add(entitlement)
    await catalog_db.flush()
    stats = await apply_to_source(catalog_db, source.id, actor="admin")
    await catalog_db.commit()
    assert stats["linked"] == 1 and stats["flagged"] == 0
    assert entitlement.is_privileged is False
    link = await catalog_db.get(EntitlementCatalogLink, entitlement.id)
    assert link is not None


# ---------------------------------------------------------------------------------------------
# 5. Sync hook: auto-link runs after every sync and can never fail it
# ---------------------------------------------------------------------------------------------


def _file_source(name: str, groups: str) -> DataSource:
    config = {
        "delimiter": ",",
        "has_header": True,
        "multi_value_sep": ";",
        "columns": ["id", "name", "email", "groups"],
        "mapping": {
            "native_id": "id",
            "account_name": "name",
            "email": "email",
            "entitlements": ["groups"],
        },
    }
    source = DataSource(name=name, source_type="delimited_file", connector_config=config)
    from app.models.source import SourceFile

    source.files.append(
        SourceFile(
            filename="employees.csv",
            content=f"id,name,email,groups\n1,A,a@x.com,{groups}\n".encode(),
        )
    )
    return source


async def test_sync_hook_runs_and_audits(db: AsyncSession) -> None:
    """After a successful sync the catalog hook runs and writes one summary audit entry."""
    from app.services.sync_service import run_sync

    source = _file_source("Employees", "User Administrator;Everyone")
    db.add(source)
    await db.flush()
    await run_sync(db, source, trigger="manual", actor="admin")
    names = {
        row.name: row
        for row in (
            await db.execute(select(Entitlement).where(Entitlement.source_id == source.id))
        ).scalars()
    }
    # A delimited-file source has no vendor preference, so nothing is auto-linked ...
    assert names["User Administrator"].is_privileged is False
    assert await db.scalar(select(EntitlementCatalogLink)) is None
    # ... but the hook still ran and audited one summary entry for the source.
    entries = (
        (await db.execute(select(AuditEntry).where(AuditEntry.action == "catalog.apply")))
        .scalars()
        .all()
    )
    assert len(entries) == 1
    assert entries[0].details == {
        "source_id": source.id,
        "linked": 0,
        "flagged": 0,
        "suggested": 0,
    }


async def test_sync_hook_records_pattern_suggestions(db: AsyncSession) -> None:
    """A naming pattern for the connector type turns fresh entitlements into suggestions."""
    from app.services.sync_service import run_sync

    await ensure_seeded(db)
    row = await db.get(CatalogSettings, 1)
    assert row is not None
    row.naming_patterns = {"delimited_file": [r"^(?i)(?:AAD|Entra)[-_ .](.+)$"]}
    source = _file_source("Employees", "AAD-Global Administrator")
    db.add(source)
    await db.flush()
    await run_sync(db, source, trigger="manual", actor="admin")
    entitlement = await db.scalar(select(Entitlement).where(Entitlement.source_id == source.id))
    link = await db.scalar(select(EntitlementCatalogLink))
    assert link is not None and link.link_method == "pattern" and link.dismissed is False
    assert entitlement is not None and entitlement.is_privileged is False  # suggestion only
    assert any("Catalog: 1 suggested" in line for line in (await db.scalar(select(SyncRun))).logs)


async def test_sync_hook_failure_never_fails_sync(db: AsyncSession, monkeypatch) -> None:
    from app.services.sync_service import run_sync

    source = _file_source("Employees", "User Administrator")
    db.add(source)
    await db.flush()

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("catalog down")

    monkeypatch.setattr("app.services.catalog.effects.apply_to_source", _boom)
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    assert any("Catalog auto-link skipped" in line for line in run.logs)


async def test_entra_sync_auto_links_directory_roles_by_catalog_key(db: AsyncSession) -> None:
    """End to end: Graph directory roles become ``role`` entitlements whose ``catalog_key``
    links them at confidence 1.0 and raises the privilege flag through the sync hook."""
    import app.services.connectors.entra as entra_module
    from app.services.sync_service import run_sync
    from tests.test_entra_connector import CONFIG as ENTRA_CONFIG
    from tests.test_entra_connector import route

    source = DataSource(
        name="Contoso Entra",
        source_type="entra",
        connector_secret="super-secret-value",
        connector_config={
            **ENTRA_CONFIG,
            "include_groups": False,
            "include_app_roles": False,
        },
    )
    db.add(source)
    await db.flush()
    entra_module.TRANSPORT_OVERRIDE = httpx.MockTransport(route)
    try:
        run = await run_sync(db, source, trigger="manual", actor="admin")
    finally:
        entra_module.TRANSPORT_OVERRIDE = None
    assert run.status == "success", run.logs
    entitlements = {
        row.name: row
        for row in (
            await db.execute(select(Entitlement).where(Entitlement.source_id == source.id))
        ).scalars()
    }
    user_admin = entitlements["User Administrator"]
    assert user_admin.entitlement_type == "role"
    assert user_admin.is_privileged is True
    assert user_admin.attributes["catalog_role_key"].endswith(
        "fe930be7-5e62-47db-91af-98c3a49a38b1"
    )
    # Graph supplied a description, so the catalog left it alone (fill only when empty).
    assert user_admin.description == "Can manage users and groups."
    reader = entitlements["Global Reader"]
    assert reader.is_privileged is False
    assert reader.description.startswith("Per Microsoft Entra ID:")
    link = await db.get(EntitlementCatalogLink, user_admin.id)
    assert link is not None and link.link_method == "catalog_key" and link.confidence == 1.0
    assert any("directory role assignment(s)" in line for line in run.logs)
    # Both roles link by catalog_key; only the privileged one is flagged.
    assert any("Catalog: 2 linked, 1 flagged" in line for line in run.logs)
