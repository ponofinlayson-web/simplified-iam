"""Delimited-file connector tests: CSV/TSV parsing, mapping, multi-value, XLSX."""

from __future__ import annotations

import io

import openpyxl
import pytest
from pydantic import ValidationError

from app.schemas.source import DelimitedFileConfig
from app.services.connectors.delimited_file import (
    FileParseError,
    map_record,
    normalize_columns,
    sniff_delimiter,
)
from app.services.connectors.delimited_file import parse_records as parse_file

CONFIG = DelimitedFileConfig.model_validate(
    {
        "delimiter": ",",
        "has_header": True,
        "skip_lines": 0,
        "comment_char": "#",
        "multi_value_sep": ";",
        "mapping": {
            "native_id": "id",
            "account_name": "name",
            "display_name": "name",
            "email": "email",
            "manager": "manager",
            "department": "department",
            "entitlements": ["groups"],
        },
    }
)


def test_parse_csv_basic():
    content = (
        b"id,name,email,manager,department,groups\n"
        b"1,Alice,alice@example.com,,Eng,admins;devs\n"
        b"2,Bob,bob@example.com,alice@example.com,Eng,devs\n"
    )
    records = parse_file(content, "employees.csv", CONFIG)
    assert len(records) == 2
    assert records[0].native_id == "1"
    assert records[0].email == "alice@example.com"
    assert records[0].entitlements == ["admins", "devs"]
    assert records[1].manager == "alice@example.com"


def test_parse_skips_comments_and_blank_lines():
    content = b"# a comment line\nid,name,email,groups\n\n1,Alice,alice@example.com,admins\n"
    records = parse_file(content, "x.csv", CONFIG)
    assert len(records) == 1
    assert records[0].native_id == "1"


def test_parse_tsv_tab_delimited():
    config = CONFIG.model_copy(update={"delimiter": "\t"})
    content = b"id\tname\temail\tgroups\n1\tAlice\talice@example.com\tadmins\n"
    records = parse_file(content, "x.tsv", config)
    assert records[0].native_id == "1"
    assert records[0].entitlements == ["admins"]


def test_parse_skips_header_lines():
    config = CONFIG.model_copy(update={"skip_lines": 2})
    content = (
        b"Report generated 2026-01-01\n"
        b"second header line\n"
        b"id,name,email,groups\n"
        b"1,Alice,alice@example.com,admins\n"
    )
    records = parse_file(content, "x.csv", config)
    assert len(records) == 1
    assert records[0].account_name == "Alice"


def test_no_header_uses_explicit_columns():
    config = CONFIG.model_copy(
        update={"has_header": False, "columns": ["id", "name", "email", "groups"]}
    )
    content = b"1,Alice,alice@example.com,admins\n"
    records = parse_file(content, "x.csv", config)
    assert records[0].native_id == "1"
    assert records[0].account_name == "Alice"


def test_rows_without_native_id_are_dropped():
    content = (
        b"id,name,email,groups\n,NoId,nobody@example.com,admins\n1,Alice,alice@example.com,admins\n"
    )
    records = parse_file(content, "x.csv", CONFIG)
    assert len(records) == 1
    assert records[0].native_id == "1"


def test_multi_value_separator_custom():
    config = CONFIG.model_copy(update={"multi_value_sep": "|"})
    content = b"id,name,email,groups\n1,Alice,a@example.com,admins|devs|admins\n"
    records = parse_file(content, "x.csv", config)
    assert records[0].entitlements == ["admins", "devs"]


def test_empty_entitlement_column_yields_no_entitlements():
    content = b"id,name,email,groups\n1,Alice,a@example.com,\n"
    records = parse_file(content, "x.csv", CONFIG)
    assert records[0].entitlements == []


def test_parse_xlsx():
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["id", "name", "email", "groups"])
    sheet.append(["1", "Alice", "alice@example.com", "admins;devs"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    records = parse_file(buffer.getvalue(), "employees.xlsx", CONFIG)
    assert len(records) == 1
    assert records[0].entitlements == ["admins", "devs"]


def test_invalid_suffix_still_parses_as_text():
    content = b"id,name,email,groups\n1,Alice,a@example.com,admins\n"
    records = parse_file(content, "employees.txt", CONFIG)
    assert len(records) == 1


def test_sniff_delimiter():
    assert sniff_delimiter("a;b;c\n1;2;3") == ";"
    assert sniff_delimiter("a\tb\tc\n1\t2\t3") == "\t"
    assert sniff_delimiter("a,b,c\n1,2,3") == ","
    assert sniff_delimiter("") == ","


def test_normalize_columns_renames_by_position():
    assert normalize_columns(["a", "b", "c"], ["x", "y"]) == ["x", "y", "c"]
    assert normalize_columns(["a", "b"], ["x", "y", "z"]) == ["x", "y"]
    assert normalize_columns(["a"], []) == ["a"]
    assert normalize_columns(["id", "name"], ["", "display_name"]) == ["id", "display_name"]


def test_map_record_falls_back_to_lowercased_column_lookup():
    config = CONFIG.model_copy(
        update={"mapping": CONFIG.mapping.model_copy(update={"native_id": "ID"})}
    )
    record = map_record({"id": "42", "name": "Alice", "groups": "admins"}, config)
    assert record is not None
    assert record.native_id == "42"


def test_empty_file_raises():
    with pytest.raises(FileParseError):
        parse_file(b"", "x.csv", CONFIG)


def test_config_validation_rejects_bad_delimiter():
    with pytest.raises(ValidationError):
        DelimitedFileConfig.model_validate({**CONFIG.model_dump(), "delimiter": "::"})


def test_config_validation_rejects_bad_encoding():
    with pytest.raises(ValidationError):
        DelimitedFileConfig.model_validate({**CONFIG.model_dump(), "encoding": "utf-99"})
