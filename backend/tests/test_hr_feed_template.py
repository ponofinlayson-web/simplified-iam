"""Phase O: the HR feed template — columns, mapping, profile, and leaver semantics."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.identity import Identity
from app.models.identity_profile import IdentityProfile
from app.models.source import DataSource, SourceFile
from app.schemas.source import DelimitedFileConfig
from app.services.connector_presets import preset_by_code
from app.services.connectors.delimited_file import map_record
from app.services.connectors.hr_feed import (
    HR_COLUMNS,
    HR_FILE_MAPPING,
    HR_SAMPLE_ROWS,
    hr_correlation_config,
    hr_identity_profile_payload,
    hr_sample_csv,
    hr_source_config,
    parse_hr_feed,
)
from app.services.precedence import (
    ACTIVE_EMPLOYMENT_STATUSES,
    lifecycle_from_status,
    recompute_identities,
)
from app.services.sync_service import run_sync

SAMPLE_PATH = Path(__file__).resolve().parents[2] / "docs" / "samples" / "hr-feed.csv"


async def make_hr_source(db: AsyncSession, content: bytes | None = None) -> DataSource:
    source = DataSource(
        name="HR feed",
        source_type="delimited_file",
        is_authoritative=True,
        connector_config=hr_source_config(),
        correlation_config=hr_correlation_config(),
    )
    db.add(source)
    await db.flush()
    db.add(
        SourceFile(
            source_id=source.id,
            filename="hr-feed.csv",
            content=content if content is not None else SAMPLE_PATH.read_bytes(),
        )
    )
    await db.commit()
    return source


async def make_hr_profile(db: AsyncSession, source: DataSource) -> IdentityProfile:
    payload = hr_identity_profile_payload(source.id)
    profile = IdentityProfile(**payload)
    db.add(profile)
    await db.commit()
    return profile


async def identities(db: AsyncSession) -> dict[str, Identity]:
    return {
        identity.username: identity
        for identity in (await db.execute(select(Identity))).scalars()
        if identity.username.endswith("@example.com")
    }


# --------------------------------------------------------------------------------------
# Template data
# --------------------------------------------------------------------------------------


def test_template_columns_are_the_standard_hr_extract() -> None:
    assert HR_COLUMNS == (
        "employee_id",
        "work_email",
        "first_name",
        "last_name",
        "manager_email",
        "department",
        "job_title",
        "location",
        "country",
        "employment_status",
        "hire_date",
        "termination_date",
    )
    assert len(HR_SAMPLE_ROWS) == 12


def test_shipped_sample_matches_the_template_rows() -> None:
    lines = SAMPLE_PATH.read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(HR_COLUMNS)
    assert len(lines) == 13
    statuses = [line.split(",")[9] for line in lines[1:]]
    assert statuses.count("terminated") == 2 and statuses.count("leave") == 1


def test_template_parses_every_sample_row_and_keeps_hr_attributes() -> None:
    records = parse_hr_feed(hr_sample_csv().encode())
    assert len(records) == 12
    first = records[0]
    assert first.native_id == "E1001" and first.email == "ada.lovelace@example.com"
    assert first.first_name == "Ada" and first.last_name == "Lovelace"
    assert first.department == "Engineering" and first.title == "CTO" and first.location == "London"
    # The HR columns later phases need survive in the account attributes JSON.
    assert first.attributes["employment_status"] == "active"
    assert first.attributes["hire_date"] == "2019-03-04"
    assert first.attributes["country"] == "GB"
    assert records[10].attributes["termination_date"] == "2025-10-31"
    assert records[1].manager == "ada.lovelace@example.com"


def test_lifecycle_from_status_table() -> None:
    assert lifecycle_from_status("active") == ("active", True)
    assert lifecycle_from_status("Active") == ("active", True)
    assert lifecycle_from_status("leave") == ("leave", True)
    assert lifecycle_from_status("on-leave") == ("leave", True)
    assert lifecycle_from_status("parental leave") == ("leave", True)
    assert lifecycle_from_status("terminated") == ("terminated", False)
    assert lifecycle_from_status("inactive") == ("inactive", False)
    assert lifecycle_from_status("retired") == ("inactive", False)
    # No status column value: leave the identity alone (a source without the column must
    # not deactivate everybody).
    assert lifecycle_from_status("") == ("", True)
    assert lifecycle_from_status(None) == ("", True)


def test_preset_payload_round_trips_through_the_api_shape() -> None:
    preset = preset_by_code("hr_feed")
    assert preset["config"] == hr_source_config()
    assert preset["correlation_config"] == hr_correlation_config()
    assert preset["identity_profile"]["attribute_mappings"]


# --------------------------------------------------------------------------------------
# Through the sync pipeline
# --------------------------------------------------------------------------------------


async def test_hr_sync_builds_identities_with_profile_attributes(db: AsyncSession) -> None:
    source = await make_hr_source(db)
    await make_hr_profile(db, source)
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success", run.error
    assert run.stats["accounts_created"] == 12
    assert run.stats["identities_created"] == 12
    people = await identities(db)
    assert len(people) == 12
    ada = people["ada.lovelace@example.com"]
    assert ada.display_name == "Ada Lovelace"
    assert ada.first_name == "Ada" and ada.last_name == "Lovelace"
    assert ada.department == "Engineering" and ada.title == "CTO" and ada.location == "London"
    assert ada.lifecycle_state == "active" and ada.is_active is True
    grace = people["grace.hopper@example.com"]
    assert grace.manager_identity_id == ada.id
    # The HR columns stay on the account for later phases (I / L).
    account = next(
        a for a in (await db.execute(select(Account))).scalars() if a.native_id == "E1008"
    )
    assert account.attributes["employment_status"] == "leave"
    assert account.attributes["hire_date"] == "2021-08-09"


async def test_hr_sync_marks_leavers_inactive_and_leave_active(db: AsyncSession) -> None:
    source = await make_hr_source(db)
    await make_hr_profile(db, source)
    run = await run_sync(db, source, trigger="manual", actor="admin")
    assert run.status == "success"
    people = await identities(db)
    tim = people["tim.berners-lee@example.com"]
    assert tim.lifecycle_state == "terminated" and tim.is_active is False
    linus = people["linus.torvalds@example.com"]
    assert linus.lifecycle_state == "terminated" and linus.is_active is False
    joan = people["joan.clarke@example.com"]
    assert joan.lifecycle_state == "leave" and joan.is_active is True
    assert sum(1 for identity in people.values() if not identity.is_active) == 2


async def test_rehire_reactivates_an_identity_on_the_next_sync(db: AsyncSession) -> None:
    source = await make_hr_source(db)
    await make_hr_profile(db, source)
    await run_sync(db, source, trigger="manual", actor="admin")
    tim = (await identities(db))["tim.berners-lee@example.com"]
    assert tim.is_active is False
    rehired = hr_sample_csv().replace(
        "London,GB,terminated,2015-07-01,2025-10-31", "London,GB,active,2015-07-01,"
    )
    file = next(
        f for f in (await db.execute(select(SourceFile))).scalars() if f.source_id == source.id
    )
    file.content = rehired.encode()
    await db.commit()
    await run_sync(db, source, trigger="manual", actor="admin")
    await db.refresh(tim)
    assert tim.lifecycle_state == "active" and tim.is_active is True


async def test_recompute_from_stored_accounts_agrees_with_the_sync(db: AsyncSession) -> None:
    """Recompute (no connector) must reach the same lifecycle as the sync did."""
    source = await make_hr_source(db)
    await make_hr_profile(db, source)
    await run_sync(db, source, trigger="manual", actor="admin")
    before = {
        identity.username: (identity.lifecycle_state, identity.is_active, identity.title)
        for identity in (await identities(db)).values()
    }
    result = await recompute_identities(db)
    assert result.identities >= 12
    after = {
        identity.username: (identity.lifecycle_state, identity.is_active, identity.title)
        for identity in (await identities(db)).values()
    }
    assert after == before


async def test_leaver_keeps_its_account_rows_for_history(db: AsyncSession) -> None:
    source = await make_hr_source(db)
    await make_hr_profile(db, source)
    await run_sync(db, source, trigger="manual", actor="admin")
    account = next(
        a for a in (await db.execute(select(Account))).scalars() if a.native_id == "E1012"
    )
    # The leaver's account row stays for history, disabled like every other connector's
    # inactive account (SCIM active=false, Google suspended) — never deleted. The identity
    # carries the lifecycle state.
    assert account.is_active is False
    assert account.attributes["employment_status"] == "terminated"


def test_account_active_vocabulary_matches_lifecycle_from_status() -> None:
    """``mapping.active_values`` must agree with the identity-side vocabulary."""
    active_values = set(HR_FILE_MAPPING["active_values"])
    assert active_values == ACTIVE_EMPLOYMENT_STATUSES | {"leave", "on_leave", "parental_leave"}
    for status in sorted(active_values):
        assert lifecycle_from_status(status)[1] is True, status
    for status in ("terminated", "inactive", "retired", "fired"):
        assert status not in active_values
        assert lifecycle_from_status(status)[1] is False, status


def test_mapping_marks_rows_active_by_listed_status() -> None:
    by_id = {record.native_id: record for record in parse_hr_feed(hr_sample_csv().encode())}
    assert by_id["E1002"].attributes["is_active"] is True
    assert by_id["E1008"].attributes["is_active"] is True  # leave
    assert by_id["E1011"].attributes["is_active"] is False  # terminated
    assert by_id["E1012"].attributes["is_active"] is False


def test_mapping_without_active_values_keeps_the_truthy_vocabulary() -> None:
    config = DelimitedFileConfig.model_validate(
        {"mapping": {"native_id": "id", "is_active": "flag"}, "has_header": True}
    )
    rows = [{"id": "1", "flag": "yes"}, {"id": "2", "flag": "disabled"}, {"id": "3", "flag": ""}]
    flags = [map_record(row, config).attributes["is_active"] for row in rows]
    # An empty cell carries no information: the row stays active.
    assert flags == [True, False, True]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("active", "active"),
        ("leave", "leave"),
        ("terminated", "terminated"),
        ("retired", "inactive"),
    ],
)
async def test_status_to_lifecycle_through_the_profile(
    db: AsyncSession, status: str, expected: str
) -> None:
    rows = [
        "employee_id,work_email,first_name,last_name,manager_email,department,job_title,location,country,employment_status,hire_date,termination_date"
    ]
    rows.append(f"E2001,person@example.com,Pat,Person,,Ops,Operator,Leeds,GB,{status},2020-01-01,")
    source = await make_hr_source(db, content=("\n".join(rows) + "\n").encode())
    await make_hr_profile(db, source)
    await run_sync(db, source, trigger="manual", actor="admin")
    person = (await identities(db))["person@example.com"]
    assert person.lifecycle_state == expected
    assert person.is_active is (expected in ("active", "leave"))
