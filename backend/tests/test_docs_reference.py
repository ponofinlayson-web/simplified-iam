"""The generated documentation must match the code it is generated from.

``scripts/gen_docs_reference.py`` derives the environment-variable table from the ``Settings``
class, the RBAC matrix from the FastAPI dependency graph, the screenshot index from
``docs/screenshots/`` + the captions file, and ``openapi.json`` from the app. These tests
regenerate into a temporary directory and assert the committed files are byte-identical, so a
later phase that adds a setting, a route or a screenshot fails CI until the docs are
regenerated — see ``docs/site/CONTRIBUTING.md``.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "gen_docs_reference.py"


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_docs_reference", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_docs_reference"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gen():
    return _load_generator()


def test_generated_reference_files_match_the_commit(gen, tmp_path: Path) -> None:
    """Every generated file must be byte-identical to the one in docs/site/."""
    results = gen.generate(tmp_path)
    assert results, "the generator produced nothing"
    drift = [rel for rel, content in results.items() if gen._committed(rel) != content]
    assert not drift, (
        "Generated docs are stale. Run `cd backend && uv run python "
        f"../scripts/gen_docs_reference.py` and commit: {drift}"
    )


def test_every_settings_field_is_documented(gen) -> None:
    """A new Settings field without a description in ENV_GROUPS must fail, not ship silent."""
    from app.core.settings import Settings

    described = {name for rows in gen.ENV_GROUPS.values() for name, _ in rows}
    assert set(Settings.model_fields) == described


def test_every_env_example_variable_is_a_setting(gen) -> None:
    """.env.example must not advertise a variable the app silently ignores."""
    import re

    from app.core.settings import Settings

    names = set()
    for line in gen.ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^#?\s*(SIA_[A-Z0-9_]+)=", line)
        if match:
            names.add(match.group(1))
    field_vars = {gen._env_var_name(n) for n in Settings.model_fields}
    assert names - field_vars - gen.ENV_EXAMPLE_IGNORED == set()


def test_every_screenshot_has_a_caption_and_vice_versa(gen) -> None:
    files = {p.name for p in gen.SHOTS_DIR.glob("*.png")}
    captions = set(gen.load_captions())
    assert files == captions


def test_openapi_document_is_valid_and_complete(gen) -> None:
    """openapi.json parses, has the expected document shape and covers every router tag."""
    doc = json.loads(gen.render_openapi())
    assert doc["openapi"].startswith("3.")
    assert doc["info"]["title"] == "Simplified-IAM"
    paths = doc["paths"]
    assert len(paths) > 100, "the OpenAPI document lost most of its paths"
    tags = {op.get("tags", [None])[0] for ops in paths.values() for op in ops.values()}
    assert {"auth", "sources", "campaigns", "requests"} <= tags


def test_rbac_page_lists_every_operation(gen) -> None:
    rows = gen.collect_rbac()
    paths = {(row[0], row[1]) for row in rows}
    doc = json.loads(gen.render_openapi())
    expected = {
        (method.upper(), path)
        for path, ops in doc["paths"].items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    assert expected <= paths, sorted(expected - paths)[:5]


def test_rbac_labels_are_from_the_vocabulary(gen) -> None:
    allowed = set(gen.ROLE_LABELS.values())
    for row in gen.collect_rbac():
        assert row[4] in allowed, row


def test_connector_presets_page_lists_every_shipped_preset(gen) -> None:
    """Every preset the API serves appears on the generated page — the HR template (built in
    code) and every JSON file under backend/app/data/connector_presets/."""
    from app.services.connector_presets import PRESET_DIR, all_presets

    page = gen.render_connector_presets()
    presets = all_presets()
    assert presets, "the loader returned no presets"
    esc = gen._mdx_text
    for preset in presets:
        assert f"| `{preset['code']}` | {esc(preset['label'])} |" in page, preset["code"]
        for note in preset.get("notes", []):
            # MDX would read '<userId>' as a tag: the page carries the escaped form.
            assert esc(note) in page, (preset["code"], note)
    files = sorted(PRESET_DIR.glob("*.json"))
    assert files, "no shipped preset files"
    shipped_codes = {p.stem for p in files}
    assert shipped_codes <= {preset["code"] for preset in presets}, shipped_codes
    assert "<AccordionGroup>" in page and "Do not edit this page." in page


def test_connector_presets_page_is_registered(gen) -> None:
    assert "reference/connector-presets.mdx" in gen.GENERATED
    assert "reference/connector-presets" in gen.ROOT.joinpath(
        "docs", "site", "docs.json"
    ).read_text(encoding="utf-8")
