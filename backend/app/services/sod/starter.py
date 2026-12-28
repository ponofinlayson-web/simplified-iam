"""Load the shipped separation-of-duties example policies (``starter-sod.json``)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA = Path(__file__).resolve().parents[1] / "data" / "policies" / "starter-sod.json"


@lru_cache(maxsize=1)
def load_examples() -> list[dict[str, Any]]:
    """The example policies (a list of dicts), or ``[]`` when the file is absent or broken."""
    if not _DATA.is_file():
        return []
    try:
        return json.loads(_DATA.read_text(encoding="utf-8")).get("policies", [])
    except (OSError, ValueError):
        return []
