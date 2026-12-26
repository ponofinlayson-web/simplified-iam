"""HR feed template: the standard delimited-file HR source plus its identity profile.

The template is data, not a new connector type. An HR feed is a ``delimited_file`` source
whose mapping, correlation criteria and authoritative identity profile are pre-filled from
:data:`HR_TEMPLATE`, so the wizard's "HR feed (standard template)" quick-start and the
``GET /api/sources/presets`` endpoint hand the frontend one payload. ``employment_status``
drives the identity's lifecycle (``active`` / ``leave`` → active, anything else → a leaver)
through the profile's ``lifecycle_state`` mapping, which sync and recompute both honour.
"""

from __future__ import annotations

import copy
import csv
import io
from typing import Any

from app.schemas.source import DelimitedFileConfig
from app.services.connectors.delimited_file import MappedRecord, parse_records

HR_PRESET_CODE = "hr_feed"
HR_PRESET_LABEL = "HR feed (standard template)"

HR_COLUMNS: tuple[str, ...] = (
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

# Column → account field (``FileMapping`` keys). ``native_id`` is the employee id.
HR_FILE_MAPPING: dict[str, Any] = {
    "native_id": "employee_id",
    "account_name": "work_email",
    "email": "work_email",
    "manager": "manager_email",
    "department": "department",
    "title": "job_title",
    "location": "location",
    "first_name": "first_name",
    "last_name": "last_name",
    "entitlements": [],
    # A leaver's account is disabled on the next sync (never deleted) — the same vocabulary
    # the identity profile's lifecycle_state mapping uses.
    "is_active": "employment_status",
    # Must stay in step with precedence.lifecycle_from_status (pinned by test_hr_feed_template).
    "active_values": [
        "active",
        "sabbatical",
        "secondment",
        "probation",
        "leave",
        "on_leave",
        "parental_leave",
    ],
}

# Identity attribute ← source column. ``display_name`` is composed from the name parts by
# the profile engine; ``lifecycle_state`` reads the employment status.
HR_PROFILE_MAPPINGS: tuple[dict[str, str], ...] = (
    {"identity_attr": "username", "source_attr": "work_email", "transform": "lower"},
    {"identity_attr": "email", "source_attr": "work_email", "transform": "lower"},
    {"identity_attr": "first_name", "source_attr": "first_name", "transform": "none"},
    {"identity_attr": "last_name", "source_attr": "last_name", "transform": "none"},
    {"identity_attr": "department", "source_attr": "department", "transform": "none"},
    {"identity_attr": "title", "source_attr": "job_title", "transform": "none"},
    {"identity_attr": "location", "source_attr": "location", "transform": "none"},
    {"identity_attr": "manager", "source_attr": "manager_email", "transform": "none"},
    {"identity_attr": "lifecycle_state", "source_attr": "employment_status", "transform": "none"},
)

# Correlation order: work email first, then the employee id (stable across renames).
HR_CORRELATION: tuple[dict[str, Any], ...] = (
    {"account_attr": "email", "identity_attr": "email", "ignore_case": True},
    {"account_attr": "native_id", "identity_attr": "username", "ignore_case": True},
)

HR_TEMPLATE: dict[str, Any] = {
    "code": HR_PRESET_CODE,
    "label": HR_PRESET_LABEL,
    "source_type": "delimited_file",
    "description": (
        "Standard HR extract: one row per employee. The authoritative identity profile "
        "derives department, title, location, manager and lifecycle from it; "
        "employment_status other than active/leave marks a leaver inactive."
    ),
    "columns": list(HR_COLUMNS),
    "config": {
        "delimiter": ",",
        "has_header": True,
        "encoding": "utf-8",
        "skip_lines": 0,
        "comment_char": "#",
        "multi_value_sep": ";",
        "columns": list(HR_COLUMNS),
        "mapping": dict(HR_FILE_MAPPING),
    },
    "correlation_config": [dict(criterion) for criterion in HR_CORRELATION],
    "identity_profile": {
        "name": "HR feed profile",
        "priority": 10,
        "auth_mode": "local",
        "attribute_mappings": [dict(mapping) for mapping in HR_PROFILE_MAPPINGS],
        "is_active": True,
    },
    "is_authoritative": True,
}

# Twelve sample employees: nine active, one on leave, two terminated (one with an end date
# in the past, one that is simply marked). The manager chain references other rows only.
HR_SAMPLE_ROWS: tuple[tuple[str, ...], ...] = (
    (
        "E1001",
        "ada.lovelace@example.com",
        "Ada",
        "Lovelace",
        "",
        "Engineering",
        "CTO",
        "London",
        "GB",
        "active",
        "2019-03-04",
        "",
    ),
    (
        "E1002",
        "grace.hopper@example.com",
        "Grace",
        "Hopper",
        "ada.lovelace@example.com",
        "Engineering",
        "Staff Engineer",
        "London",
        "GB",
        "active",
        "2020-06-01",
        "",
    ),
    (
        "E1003",
        "alan.turing@example.com",
        "Alan",
        "Turing",
        "grace.hopper@example.com",
        "Engineering",
        "Senior Engineer",
        "Manchester",
        "GB",
        "active",
        "2021-01-11",
        "",
    ),
    (
        "E1004",
        "katherine.johnson@example.com",
        "Katherine",
        "Johnson",
        "ada.lovelace@example.com",
        "Finance",
        "Finance Director",
        "New York",
        "US",
        "active",
        "2018-09-17",
        "",
    ),
    (
        "E1005",
        "dorothy.vaughan@example.com",
        "Dorothy",
        "Vaughan",
        "katherine.johnson@example.com",
        "Finance",
        "Accountant",
        "New York",
        "US",
        "active",
        "2022-02-28",
        "",
    ),
    (
        "E1006",
        "mary.jackson@example.com",
        "Mary",
        "Jackson",
        "ada.lovelace@example.com",
        "People",
        "HR Business Partner",
        "Leeds",
        "GB",
        "active",
        "2020-11-02",
        "",
    ),
    (
        "E1007",
        "margaret.hamilton@example.com",
        "Margaret",
        "Hamilton",
        "grace.hopper@example.com",
        "Engineering",
        "Engineering Manager",
        "Boston",
        "US",
        "active",
        "2017-05-15",
        "",
    ),
    (
        "E1008",
        "joan.clarke@example.com",
        "Joan",
        "Clarke",
        "alan.turing@example.com",
        "Engineering",
        "Site Reliability Engineer",
        "London",
        "GB",
        "leave",
        "2021-08-09",
        "",
    ),
    (
        "E1009",
        "radia.perlman@example.com",
        "Radia",
        "Perlman",
        "margaret.hamilton@example.com",
        "Engineering",
        "Network Engineer",
        "Boston",
        "US",
        "active",
        "2019-12-01",
        "",
    ),
    (
        "E1010",
        "barbara.liskov@example.com",
        "Barbara",
        "Liskov",
        "margaret.hamilton@example.com",
        "Engineering",
        "Principal Engineer",
        "Boston",
        "US",
        "active",
        "2016-04-04",
        "",
    ),
    (
        "E1011",
        "tim.berners-lee@example.com",
        "Tim",
        "Berners-Lee",
        "grace.hopper@example.com",
        "Engineering",
        "Software Engineer",
        "London",
        "GB",
        "terminated",
        "2015-07-01",
        "2025-10-31",
    ),
    (
        "E1012",
        "linus.torvalds@example.com",
        "Linus",
        "Torvalds",
        "grace.hopper@example.com",
        "Engineering",
        "Systems Engineer",
        "Helsinki",
        "FI",
        "terminated",
        "2014-01-06",
        "2025-12-15",
    ),
)


def hr_source_config() -> dict[str, Any]:
    """The ``DelimitedFileConfig`` payload for a new HR feed source (a fresh copy)."""
    return {"delimiter": ",", "has_header": True, **_copy(HR_TEMPLATE["config"])}


def hr_correlation_config() -> list[dict[str, Any]]:
    return [dict(criterion) for criterion in HR_CORRELATION]


def hr_identity_profile_payload(source_id: int) -> dict[str, Any]:
    """The ``POST /api/identity-profiles`` payload for an HR feed's authoritative profile."""
    payload = _copy(HR_TEMPLATE["identity_profile"])
    payload["source_id"] = source_id
    return payload


def hr_sample_csv() -> str:
    """The shipped sample as CSV text (header + 12 rows)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HR_COLUMNS)
    for row in HR_SAMPLE_ROWS:
        writer.writerow(row)
    return buffer.getvalue()


def parse_hr_feed(content: bytes, filename: str = "hr-feed.csv") -> list[MappedRecord]:
    """Parse an HR extract with the template config (the sample or a real export)."""
    config = DelimitedFileConfig.model_validate(hr_source_config())
    return parse_records(content, filename, config)


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


__all__ = [
    "HR_COLUMNS",
    "HR_CORRELATION",
    "HR_FILE_MAPPING",
    "HR_PRESET_CODE",
    "HR_PRESET_LABEL",
    "HR_PROFILE_MAPPINGS",
    "HR_SAMPLE_ROWS",
    "HR_TEMPLATE",
    "hr_correlation_config",
    "hr_identity_profile_payload",
    "hr_sample_csv",
    "hr_source_config",
    "parse_hr_feed",
]
