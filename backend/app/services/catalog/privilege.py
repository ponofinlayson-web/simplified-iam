"""Sensitive-action rules: turn a role's directory actions into an explainable privileged flag.

The rule set lives in ``app/data/role_catalog/sensitive-actions.json`` so it can be read in the
UI and changed without code. It implements Microsoft's ``unifiedRoleDefinition.isPrivileged``
semantics — a role is privileged when it contains at least one *sensitive* resource action —
with a pattern list that is ours, because Microsoft does not publish one.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

RULES_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "role_catalog"
RULES_FILE = RULES_PATH / "sensitive-actions.json"


@lru_cache(maxsize=1)
def _rules() -> dict[str, Any]:
    """Load and cache the shipped rule set."""
    return json.loads(RULES_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _compiled() -> tuple[list[re.Pattern[str]], list[re.Pattern[str]]]:
    """Compiled include/exclude patterns (rebuilt together with ``_rules``)."""
    rules = _rules()
    include = tuple(_compile(str(item)) for item in rules.get("include") or [])
    exclude = tuple(_compile(str(item)) for item in rules.get("exclude") or [])
    return list(include), list(exclude)


def rules_document() -> dict[str, Any]:
    """The rule set as shipped, for the UI (include, exclude, description)."""
    return dict(_rules())


def reload_rules() -> None:
    """Drop the cached rule set (tests and a data refresh)."""
    _rules.cache_clear()
    _compiled.cache_clear()


def _compile(pattern: str) -> re.Pattern[str]:
    """Compile a slash-separated glob: ``*`` inside a segment, ``**`` across segments.

    ``**/read`` matches ``read`` and ``a/b/read``; ``roleManagement/**`` matches the node
    itself and everything below it.
    """
    escaped = re.escape(pattern)
    escaped = escaped.replace(r"\*\*/", "(?:[^/]+/)*")
    escaped = escaped.replace(r"/\*\*", "(?:/.+)?")
    escaped = escaped.replace(r"\*\*", ".+")
    escaped = escaped.replace(r"\*", "[^/]*")
    return re.compile("^" + escaped + "$")


def _matches(action: str, patterns: list[re.Pattern[str]]) -> bool:
    return any(pattern.match(action) for pattern in patterns)


def sensitive_actions(actions: list[str]) -> list[str]:
    """Return the actions that make a role privileged, in the order they appear."""
    rules = _rules()
    namespace = str(rules.get("scope_namespace") or "microsoft.directory")
    include, exclude = _compiled()
    out: list[str] = []
    for action in actions or []:
        text = str(action).strip()
        if not text.startswith(namespace + "/"):
            continue
        if _matches(text, include) and not _matches(text, exclude):
            out.append(text)
    return out


def detail_for(actions: list[str]) -> str | None:
    """Human-readable ``privileged_detail`` for a role's sensitive actions."""
    matched = sensitive_actions(actions)
    if not matched:
        return None
    shown = "; ".join(matched[:5])
    suffix = f"; +{len(matched) - 5} more" if len(matched) > 5 else ""
    return f"matched: {shown}{suffix}"


__all__ = ["RULES_FILE", "detail_for", "reload_rules", "sensitive_actions"]
