"""Connector presets: shipped Web API presets and the HR feed template, as one list.

A preset is a *starting point* the wizard applies to a new source: the frontend fills the
connection form from ``config`` and the operator completes the tenant-specific values. Every
shipped Web API preset must validate into a :class:`WebApiConfig` (``test_connector_presets``
pins that), so a preset can never hand the wizard a config the backend would reject.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.schemas.source import DelimitedFileConfig, WebApiConfig
from app.services.connectors.hr_feed import HR_TEMPLATE, hr_source_config

PRESET_DIR = Path(__file__).resolve().parent.parent / "data" / "connector_presets"

PRESET_KEYS = ("code", "label", "source_type", "vendor", "description", "notes", "config")

CONFIG_MODELS = {
    "web_api": WebApiConfig,
    "delimited_file": DelimitedFileConfig,
}


def _load_file(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    missing = [key for key in ("code", "label", "source_type", "config") if key not in data]
    if missing:
        raise ValueError(f"connector preset {path.name} is missing {', '.join(missing)}")
    model = CONFIG_MODELS.get(data["source_type"])
    if model is None:
        raise ValueError(
            f"connector preset {path.name} has unsupported source_type {data['source_type']!r}"
        )
    model.model_validate(data["config"])
    return {key: data.get(key) for key in PRESET_KEYS if key in data}


def file_presets(preset_dir: Path = PRESET_DIR) -> list[dict[str, Any]]:
    """Every shipped file-based preset (Web API and delimited file), sorted by code."""
    return [_load_file(path) for path in sorted(preset_dir.glob("*.json"))]


def all_presets() -> list[dict[str, Any]]:
    """The HR feed template first (it is the quick-start), then the file-based presets."""
    return [_hr_preset(), *file_presets()]


def _hr_preset() -> dict[str, Any]:
    DelimitedFileConfig.model_validate(hr_source_config())
    return {
        "code": HR_TEMPLATE["code"],
        "label": HR_TEMPLATE["label"],
        "source_type": "delimited_file",
        "vendor": "HR",
        "description": HR_TEMPLATE["description"],
        "notes": [
            "Upload the HR extract after choosing the template: the mapping, correlation "
            "criteria and authoritative identity profile are pre-filled.",
            "employment_status active or leave keeps the identity active; any other value "
            "(terminated, retired, …) marks the identity inactive.",
        ],
        "config": hr_source_config(),
        "correlation_config": [dict(criterion) for criterion in HR_TEMPLATE["correlation_config"]],
        "identity_profile": json.loads(json.dumps(HR_TEMPLATE["identity_profile"])),
        "is_authoritative": HR_TEMPLATE["is_authoritative"],
    }


def preset_by_code(code: str) -> dict[str, Any] | None:
    for preset in all_presets():
        if preset["code"] == code:
            return preset
    return None
