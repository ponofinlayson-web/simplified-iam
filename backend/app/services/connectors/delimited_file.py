"""Delimited-file connector: CSV/TSV/XLSX parsing, column mapping and record building."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from functools import cache
from typing import Any

import openpyxl

from app.schemas.source import DelimitedFileConfig
from app.services.connectors.http_common import truthy

SUPPORTED_SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"}


class FileParseError(ValueError):
    """Raised when a file cannot be parsed or mapped."""


@dataclass
class ParsedTable:
    """Raw parsed table (headers + rows of string values)."""

    columns: list[str]
    rows: list[list[str]]

    def row_count(self) -> int:
        return len(self.rows)


@dataclass
class MappedRecord:
    """One account mapped from a source row."""

    native_id: str
    account_name: str | None = None
    display_name: str | None = None
    email: str | None = None
    manager: str | None = None
    department: str | None = None
    title: str | None = None
    location: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    entitlements: list[str] = field(default_factory=list)
    # Entitlement name → type override; connectors that mix groups and app roles use it.
    entitlement_types: dict[str, str] = field(default_factory=dict)
    # Entitlement names that are privileged access (from mapping.privileged_entitlements).
    privileged_entitlements: set[str] = field(default_factory=set)
    attributes: dict[str, Any] = field(default_factory=dict)


def sniff_delimiter(text: str, fallback: str = ",") -> str:
    """Guess the delimiter from the first non-empty line."""
    for line in text.splitlines():
        if line.strip():
            best, best_count = fallback, 0
            for candidate in (",", ";", "\t", "|"):
                count = line.count(candidate)
                if count > best_count:
                    best, best_count = candidate, count
            return best
    return fallback


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_xlsx(content: bytes) -> ParsedTable:
    """Parse the first worksheet of an XLSX workbook."""
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # pragma: no cover - openpyxl error variety
        raise FileParseError(f"Could not read workbook: {exc}") from exc
    sheet = workbook.worksheets[0]
    rows: list[list[str]] = []
    for raw in sheet.iter_rows(values_only=True):
        rows.append(["" if cell is None else str(cell) for cell in raw])
    if not rows:
        return ParsedTable(columns=[], rows=[])
    columns = [name.strip() for name in rows[0]]
    return ParsedTable(columns=columns, rows=[r for r in rows[1:] if any(c.strip() for c in r)])


def parse_delimited_text(text: str, config: DelimitedFileConfig) -> ParsedTable:
    """Parse delimited text into headers + rows, applying skip/comment rules."""
    lines = text.splitlines()
    if config.skip_lines:
        lines = lines[config.skip_lines :]
    if config.comment_char:
        lines = [line for line in lines if not line.startswith(config.comment_char)]
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=config.delimiter)
    raw_rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not raw_rows:
        return ParsedTable(columns=[], rows=[])
    if config.has_header:
        columns = [name.strip() for name in raw_rows[0]]
        body = raw_rows[1:]
    else:
        width = max(len(row) for row in raw_rows)
        columns = config.columns[:width] or [f"column_{i + 1}" for i in range(width)]
        body = raw_rows
    return ParsedTable(columns=columns, rows=body)


def normalize_columns(columns: list[str], explicit: list[str]) -> list[str]:
    """Apply explicit column names, keeping positional order.

    When fewer explicit names than detected columns are supplied, the detected
    names are kept for the remainder. Explicit names always win for the
    positions they cover.
    """
    if not explicit:
        return columns
    merged = list(columns)
    for index, name in enumerate(explicit):
        if index >= len(merged):
            break
        if name:
            merged[index] = name
    return merged


def _row_dict(columns: list[str], row: list[str]) -> dict[str, str]:
    data: dict[str, str] = {}
    for index, column in enumerate(columns):
        data[column] = row[index] if index < len(row) else ""
    return data


def _split_multi(value: str | None, separator: str) -> list[str]:
    if not value:
        return []
    parts = value.split(separator) if separator and separator in value else [value]
    seen: list[str] = []
    for part in parts:
        text = part.strip()
        if text and text not in seen:
            seen.append(text)
    return seen


@cache
def _active_set(active_values: tuple[str, ...]) -> frozenset[str]:
    """The normalized ``active_values`` set, computed once per distinct list."""
    return frozenset(
        item.strip().lower().replace("-", "_").replace(" ", "_") for item in active_values
    )


def _mapped_active(raw: str | None, active_values: list[str]) -> bool:
    """``is_active`` for a mapped column: membership in ``active_values``, else truthy."""
    if raw is None:
        return True
    if active_values:
        normalized = raw.strip().lower().replace("-", "_").replace(" ", "_")
        return normalized in _active_set(tuple(active_values))
    return truthy(raw) is not False


def map_record(data: dict[str, str], config: DelimitedFileConfig) -> MappedRecord | None:
    """Map one parsed row to an account record; returns None when no native id."""
    mapping = config.mapping

    # Clean every column once (strip), then resolve every mapped field from that cleaned
    # table. ``lookup`` carries a lower-cased alias per column so a case-tolerant lookup is a
    # plain dict read — no re-strip, no per-field ``str(value)`` churn.
    cleaned: dict[str, str] = {}
    lookup: dict[str, str] = {}
    for key, raw in data.items():
        text = _clean(raw)
        if text is None:
            continue
        cleaned[key] = text
        lookup[key] = text
        lowered = key.lower()
        if lowered != key:
            lookup.setdefault(lowered, text)

    def value(column: str | None) -> str | None:
        if not column:
            return None
        text = lookup.get(column)
        return text if text is not None else lookup.get(column.lower())

    native_id = value(mapping.native_id)
    if not native_id:
        return None

    record = MappedRecord(
        native_id=native_id,
        account_name=value(mapping.account_name),
        display_name=value(mapping.display_name),
        email=value(mapping.email),
        manager=value(mapping.manager),
        department=value(mapping.department),
        title=value(mapping.title),
        location=value(mapping.location),
        first_name=value(getattr(mapping, "first_name", None)),
        last_name=value(getattr(mapping, "last_name", None)),
    )
    if not record.account_name:
        record.account_name = record.display_name or native_id
    for column in mapping.entitlements:
        values = _split_multi(value(column), config.multi_value_sep)
        record.entitlements.extend(values)
        if column in mapping.privileged_entitlements or column.lower() in (
            name.lower() for name in mapping.privileged_entitlements
        ):
            record.privileged_entitlements.update(values)
    record.attributes = cleaned
    record.attributes["is_active"] = _mapped_active(value(mapping.is_active), mapping.active_values)
    # Canonical keys mirror the mapped/cleaned fields so identity profile
    # mappings can reference them regardless of the source column casing.
    for key, mapped in (
        ("department", record.department),
        ("manager", record.manager),
        ("display_name", record.display_name),
        ("title", record.title),
        ("location", record.location),
        ("email", record.email),
        ("first_name", record.first_name),
        ("last_name", record.last_name),
    ):
        if mapped is not None:
            record.attributes[key] = mapped
    return record


def parse_file(
    content: bytes, filename: str, config: DelimitedFileConfig
) -> tuple[list[MappedRecord], list[str]]:
    """Parse file bytes into mapped account records plus the effective columns."""
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in {".xlsx", ".xlsm"}:
        table = parse_xlsx(content)
    else:
        text = content.decode(config.encoding, errors="replace")
        table = parse_delimited_text(text, config)
    if not table.columns:
        raise FileParseError("File has no columns; check delimiter and header settings")
    effective_config = config.model_copy(
        update={"columns": normalize_columns(table.columns, config.columns)}
    )
    columns = effective_config.columns
    records: list[MappedRecord] = []
    for row in table.rows:
        record = map_record(_row_dict(columns, row), effective_config)
        if record:
            records.append(record)
    return records, list(columns)


def parse_records(content: bytes, filename: str, config: DelimitedFileConfig) -> list[MappedRecord]:
    """Parse file bytes into mapped account records (records only)."""
    return parse_file(content, filename, config)[0]


def detect_columns(content: bytes, filename: str, config: dict[str, Any]) -> dict[str, Any]:
    """Detect columns and row count without requiring a field mapping."""
    base = {key: value for key, value in config.items() if key not in ("mapping", "columns")}
    sniff = DelimitedFileConfig.model_validate({**base, "mapping": {"native_id": "__probe__"}})
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in {".xlsx", ".xlsm"}:
        table = parse_xlsx(content)
    else:
        text = content.decode(sniff.encoding, errors="replace")
        table = parse_delimited_text(text, sniff)
    return {
        "columns": list(table.columns),
        "row_count": table.row_count(),
        "delimiter": sniff.delimiter,
        "has_header": sniff.has_header,
    }


def preview_file(
    content: bytes, filename: str, config: DelimitedFileConfig, limit: int = 20
) -> dict[str, Any]:
    """Parse a file and return detected columns, row count and a mapped sample."""
    records, columns = parse_file(content, filename, config)
    return {
        "columns": columns,
        "row_count": len(records),
        "preview": [
            {key: value for key, value in record.__dict__.items() if key != "attributes"}
            | {"attributes": dict(record.attributes)}
            for record in records[:limit]
        ],
        "delimiter": config.delimiter,
        "has_header": config.has_header,
    }
