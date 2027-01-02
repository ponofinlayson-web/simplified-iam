"""Privileged entitlement columns: verified export schemas drive ``Entitlement.is_privileged``.

A delimited mapping may name columns whose loaded values are privileged access (a verified
export schema's privileged flag). Aggregation applies the flag raise-only: it can raise an
entitlement to privileged but never clear a flag set by a connector or a catalog link.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entitlement import Entitlement
from app.models.source import DataSource
from app.schemas.source import DelimitedFileConfig
from app.services.aggregation import apply_snapshot
from app.services.connectors.delimited_file import parse_records


def _config(privileged: list[str]) -> DelimitedFileConfig:
    return DelimitedFileConfig.model_validate(
        {
            "delimiter": ",",
            "has_header": True,
            "multi_value_sep": ";",
            "mapping": {
                "native_id": "id",
                "account_name": "name",
                "entitlements": ["roles", "groups"],
                "privileged_entitlements": privileged,
            },
        }
    )


def test_map_record_flags_values_of_privileged_columns() -> None:
    content = (
        b"id,name,roles,groups\n1,Alice,Super Admin;Viewer,everyone\n2,Bob,Viewer,contractors\n"
    )
    records = parse_records(content, "x.csv", _config(["roles"]))
    assert records[0].entitlements == ["Super Admin", "Viewer", "everyone"]
    assert records[0].privileged_entitlements == {"Super Admin", "Viewer"}
    assert records[1].privileged_entitlements == {"Viewer"}


def test_map_record_without_privileged_columns_flags_nothing() -> None:
    content = b"id,name,roles,groups\n1,Alice,Super Admin,everyone\n"
    records = parse_records(content, "x.csv", _config([]))
    assert records[0].privileged_entitlements == set()


async def test_aggregation_raises_is_privileged_and_never_lowers(db: AsyncSession):
    source = DataSource(
        name="Vendor export",
        source_type="delimited_file",
        is_authoritative=False,
        connector_config={},
    )
    db.add(source)
    await db.flush()

    def row(native_id: str, roles: list[str], groups: list[str]):
        from app.services.connectors.delimited_file import MappedRecord

        return MappedRecord(
            native_id=native_id,
            account_name=native_id,
            entitlements=[*roles, *groups],
            privileged_entitlements=set(roles) if roles else set(),
            attributes={"id": native_id, "is_active": True},
        )

    await apply_snapshot(db, source, [row("1", ["Super Admin", "Viewer"], ["everyone"])])
    await db.commit()

    by_name = {e.name: e for e in (await db.execute(select(Entitlement))).scalars().all()}
    assert by_name["Super Admin"].is_privileged is True
    assert by_name["Viewer"].is_privileged is True
    assert by_name["everyone"].is_privileged is False

    # A later snapshot where the admin de-selected the privileged column must not lower
    # an existing flag; a brand-new entitlement without the flag stays unprivileged.
    await apply_snapshot(db, source, [row("1", [], ["everyone"]), row("2", ["Viewer"], [])])
    await db.commit()
    by_name = {e.name: e for e in (await db.execute(select(Entitlement))).scalars().all()}
    assert by_name["Super Admin"].is_privileged is True, "raise-only: de-select cannot lower"
    assert by_name["everyone"].is_privileged is False
