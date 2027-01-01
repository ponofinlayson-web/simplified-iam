"""Shipped connector presets: the HR feed template, the Workday/SAP Web API presets, and the
vendor user-export CSV presets for the role-catalog applications.

Every preset must validate into the backend's own config model, and the recorded-shape
fixtures below prove the preset's paging settings actually walk a paged HR API response.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

import app.services.connectors.web_api as web_api
from app.schemas.source import DelimitedFileConfig, WebApiConfig
from app.services.connector_presets import PRESET_DIR, all_presets, preset_by_code
from app.services.connectors import fetch_snapshot, validate_config
from app.services.connectors.web_api import clear_token_cache

PRESET_CODES = (
    "hr_feed",
    "atlassian_users_csv",
    "aws_iam_credential_report",
    "datadog_users_csv",
    "entra_users_csv",
    "github_members_csv",
    "gitlab_users_csv",
    "google_workspace_users_csv",
    "okta_users_csv",
    "sap_success_factors",
    "slack_members_csv",
    "workday_raas",
    "zendesk_users_csv",
)

# The role-catalog vendor user exports. They are *account sources*: a delimited_file config
# with a field mapping, but no correlation criteria or authoritative identity profile (unlike
# hr_feed, whose template drives identity creation).
CSV_PRESET_CODES = (
    "atlassian_users_csv",
    "aws_iam_credential_report",
    "datadog_users_csv",
    "entra_users_csv",
    "github_members_csv",
    "gitlab_users_csv",
    "google_workspace_users_csv",
    "okta_users_csv",
    "slack_members_csv",
    "zendesk_users_csv",
)

WEB_API_PRESET_CODES = ("sap_success_factors", "workday_raas")


def test_preset_dir_holds_every_shipped_file_preset() -> None:
    files = sorted(path.name for path in PRESET_DIR.glob("*.json"))
    assert files == [
        "atlassian_users_csv.json",
        "aws_iam_credential_report.json",
        "datadog_users_csv.json",
        "entra_users_csv.json",
        "github_members_csv.json",
        "gitlab_users_csv.json",
        "google_workspace_users_csv.json",
        "okta_users_csv.json",
        "sap_success_factors.json",
        "slack_members_csv.json",
        "workday_raas.json",
        "zendesk_users_csv.json",
    ]


def test_shipped_presets_are_tracked_by_git() -> None:
    """The preset files live under an ignored directory (``backend/app/data/*``).

    When the connector pack first shipped, the exception for ``connector_presets/`` was missing, so
    the two Web API presets existed only on the author's disk: a clean-checkout image answered
    ``GET /api/sources/presets`` with ``hr_feed`` alone. Reading the directory (the test above)
    cannot see that; asking git can.
    """
    root = PRESET_DIR.parents[3]
    if not (root / ".git").exists():
        pytest.skip("not a git checkout")
    tracked = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", "backend/app/data/connector_presets"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    on_disk = sorted(path.relative_to(root).as_posix() for path in PRESET_DIR.glob("*.json"))
    untracked = sorted(set(on_disk) - set(tracked))
    assert not untracked, f"preset files on disk but not tracked by git: {untracked}"


def test_every_preset_validates_into_its_source_type_config() -> None:
    presets = {preset["code"]: preset for preset in all_presets()}
    assert set(presets) == set(PRESET_CODES)
    DelimitedFileConfig.model_validate(presets["hr_feed"]["config"])
    for code in CSV_PRESET_CODES:
        DelimitedFileConfig.model_validate(presets[code]["config"])
    for code in WEB_API_PRESET_CODES:
        config = presets[code]["config"]
        WebApiConfig.model_validate(config)
        validate_config("web_api", config)
        # Presets never ship a secret; the operator supplies every credential.
        assert set(config["auth"]) <= {"type", "username"}, config["auth"]
        assert "password" not in json.dumps(config).lower()


def test_vendor_csv_presets_are_non_authoritative_account_sources() -> None:
    """Vendor user exports are account sources, not authoritative HR feeds.

    Only ``hr_feed`` carries correlation criteria and an identity profile (it drives identity
    creation). A vendor CSV that silently built identities would make the quickest connector the
    most dangerous one, so these presets are config-only.
    """
    for code in CSV_PRESET_CODES:
        preset = preset_by_code(code)
        assert preset is not None, code
        assert preset["source_type"] == "delimited_file", code
        assert preset["vendor"] != "HR", code
        assert "correlation_config" not in preset, code
        assert "identity_profile" not in preset, code
        assert "is_authoritative" not in preset, code


def test_preset_payload_shape() -> None:
    for preset in all_presets():
        assert {"code", "label", "source_type", "config"} <= set(preset)
        assert preset["label"] and preset["description"]
        assert preset["notes"], preset["code"]
    assert preset_by_code("hr_feed")["source_type"] == "delimited_file"
    assert preset_by_code("nope") is None


def test_hr_preset_carries_correlation_and_profile() -> None:
    preset = preset_by_code("hr_feed")
    assert preset["is_authoritative"] is True
    criteria = preset["correlation_config"]
    assert [c["account_attr"] for c in criteria] == ["email", "native_id"]
    assert [c["identity_attr"] for c in criteria] == ["email", "username"]
    profile = preset["identity_profile"]
    assert "source_id" not in profile  # bound to the saved source at creation time
    attrs = {m["identity_attr"]: m["source_attr"] for m in profile["attribute_mappings"]}
    assert attrs["username"] == "work_email"
    assert attrs["lifecycle_state"] == "employment_status"
    assert attrs["manager"] == "manager_email"


def test_workday_preset_pages_with_page_and_limit_and_basic_auth() -> None:
    preset = preset_by_code("workday_raas")
    config = WebApiConfig.model_validate(preset["config"])
    assert config.auth.type == "basic"
    assert config.pagination.type == "limit_offset"
    assert config.pagination.limit_param == "limit"
    assert config.pagination.offset_param == "page"
    assert config.pagination.offset_unit == "pages"
    assert config.pagination.offset_start == 1
    assert config.accounts.record_path == ""


def test_success_factors_preset_uses_odata_next_link() -> None:
    preset = preset_by_code("sap_success_factors")
    config = WebApiConfig.model_validate(preset["config"])
    assert config.pagination.type == "odata_next_link"
    assert config.accounts.record_path == "d.results"
    assert config.accounts.field_map["native_id"] == "userId"


def workday_rows(start: int, count: int) -> list[dict[str, Any]]:
    return [
        {
            "employee_ID": f"E{number}",
            "user_ID": f"user{number}",
            "work_email": f"user{number}@example.com",
            "display_Name": f"User {number}",
            "department": "Engineering",
            "manager_ID": "E1001",
            "business_Title": "Software Engineer",
        }
        for number in range(start, start + count)
    ]


async def test_workday_preset_walks_page_limit_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Workday preset's page/limit paging stops on the report's short last page."""
    seen: list[dict[str, str]] = []
    page_size = 2
    report = workday_rows(1, 5)

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            seen.append(params)
            page = int(params.get("page", "1"))
            assert request.url.params.get("limit") == str(page_size)
            assert request.headers["Authorization"].startswith("Basic ")
            start = (page - 1) * page_size
            response = httpx.Response(200, json=report[start : start + page_size])
            response.request = request
            return response

    preset = preset_by_code("workday_raas")
    config = preset["config"] | {"base_url": "https://wd.example.com/ccx/service/customreport2/t/u"}
    config["accounts"] = config["accounts"] | {"endpoint": "/Get_Workers?format=json"}
    config["pagination"] = config["pagination"] | {"page_size": page_size}
    monkeypatch.setattr(web_api, "TRANSPORT_OVERRIDE", Transport())
    payload = await fetch_snapshot("web_api", config, "pw")
    # Pages 1 and 2 are full, page 3 is short (1 row) and ends the walk.
    assert [params["page"] for params in seen] == ["1", "2", "3"]
    assert len(payload["accounts"]) == 5
    assert payload["entitlement_pages"] == 0
    assert payload["accounts"][0].department == "Engineering"


def success_factors_page(
    start: int, count: int, total: int, next_link: str | None
) -> dict[str, Any]:
    rows = [
        {
            "userId": f"SF{number}",
            "username": f"sfuser{number}",
            "email": f"sf{number}@example.com",
            "defaultFullName": f"SF User {number}",
            "department": "Sales",
            "title": "Rep",
            "manager/hr/managerId": "SF1",
            "modules": "LMS|REC",
        }
        for number in range(start, start + count)
    ]
    body: dict[str, Any] = {"d": {"results": rows}}
    if next_link:
        body["d"]["__next"] = next_link
    return body


async def test_success_factors_preset_follows_d_under_next(monkeypatch: pytest.MonkeyPatch) -> None:
    """The SuccessFactors preset's odata_next_link paging follows ``d.__next``."""
    pages: dict[str, dict[str, Any]] = {
        "/odata/v2/User": success_factors_page(
            1, 2, 3, "https://sf.example.com/odata/v2/User?$skip=2"
        ),
        "/odata/v2/User?$skip=2": success_factors_page(3, 1, 3, None),
    }
    seen: list[str] = []

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            key = request.url.path + ("?" + request.url.query.decode() if request.url.query else "")
            seen.append(key)
            body = pages.get(key)
            response = (
                httpx.Response(404, json={"error": "not found"})
                if body is None
                else httpx.Response(200, json=body)
            )
            response.request = request
            return response

    preset = preset_by_code("sap_success_factors")
    config = preset["config"] | {"base_url": "https://sf.example.com/odata/v2"}
    config["pagination"] = config["pagination"] | {"page_size": 2}
    clear_token_cache()
    monkeypatch.setattr(web_api, "TRANSPORT_OVERRIDE", Transport())
    payload = await fetch_snapshot("web_api", config, "pw")
    assert seen == ["/odata/v2/User", "/odata/v2/User?$skip=2"]
    assert payload["pages"] == 2
    assert len(payload["accounts"]) == 3
    assert {a.native_id for a in payload["accounts"]} == {"SF1", "SF2", "SF3"}


async def test_presets_endpoint_lists_every_preset_in_order(admin_client) -> None:
    response = await admin_client.get("/api/sources/presets")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 13
    assert [item["code"] for item in body["items"]] == list(PRESET_CODES)
    hr = body["items"][0]
    assert hr["source_type"] == "delimited_file"
    assert hr["identity_profile"]["attribute_mappings"]
    assert hr["correlation_config"]
    # Presets never ship a secret. The AWS credential report's ``password_*`` entries are
    # *column names*, not credentials, so check the only secret-capable type's auth block.
    for item in body["items"]:
        if item["source_type"] == "web_api":
            assert set(item["config"]["auth"]) <= {"type", "username"}, item["code"]


async def test_presets_require_authentication(client) -> None:
    response = await client.get("/api/sources/presets")
    assert response.status_code == 401


async def test_presets_are_admin_only(reviewer_client, auditor_client) -> None:
    """Brief §3: the presets endpoint is admin only — a reviewer or auditor gets 403."""
    for role_client in (reviewer_client, auditor_client):
        response = await role_client.get("/api/sources/presets")
        assert response.status_code == 403, response.text


def test_preset_files_match_shipped_sample_column_names() -> None:
    """The HR preset's column list is the shipped sample's header (docs/samples/hr-feed.csv)."""
    sample = Path(__file__).resolve().parents[2] / "docs" / "samples" / "hr-feed.csv"
    header = sample.read_text(encoding="utf-8").splitlines()[0].split(",")
    assert header == preset_by_code("hr_feed")["config"]["columns"]
