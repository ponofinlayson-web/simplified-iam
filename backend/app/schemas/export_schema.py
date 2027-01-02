"""Pydantic shapes for verified vendor export schemas (shipped files and the admin API)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# The account attributes a schema column may prefill in the wizard's mapping step — exactly
# the optional columns of ``FileMapping`` plus its required key.
MAPPING_ATTRIBUTES = (
    "native_id",
    "account_name",
    "display_name",
    "first_name",
    "last_name",
    "email",
    "manager",
    "department",
    "title",
    "location",
    "is_active",
)

EXPORT_FORMATS = ("csv", "xlsx", "tsv", "json", "api_only")
CONFIDENCES = ("verified", "partial", "inferred")
ALLOWED_DELIMITERS = (",", ";", "\t", "|")


class ExportColumnData(BaseModel):
    """One column of a vendor's export, as shipped in ``data/export_schemas``."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=255)]
    description: str = ""
    attribute: Literal[MAPPING_ATTRIBUTES] | None = None  # type: ignore[valid-type]
    is_entitlement: bool = False
    is_privileged: bool = False

    @model_validator(mode="after")
    def _privileged_implies_entitlement(self) -> ExportColumnData:
        if self.is_privileged and not self.is_entitlement:
            raise ValueError("a privileged column must also be an entitlement column")
        return self


class ExportSchemaData(BaseModel):
    """One shipped vendor file, validated on load (a bad file fails loudly, not lazily)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    code: Annotated[str, Field(min_length=1, max_length=64)]
    vendor: Annotated[str, Field(min_length=1, max_length=120)]
    product: Annotated[str, Field(min_length=1, max_length=120)]
    export_name: Annotated[str, Field(min_length=1, max_length=255)]
    format: Literal[EXPORT_FORMATS]  # type: ignore[valid-type]
    delimiter: Literal[ALLOWED_DELIMITERS] = ","
    docs_url: str = ""
    reviewed_at: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    confidence: Literal[CONFIDENCES]  # type: ignore[valid-type]
    notes: list[str] = []
    sources: list[str] = []
    columns: list[ExportColumnData] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_names_and_ids(self) -> ExportSchemaData:
        names = [column.name for column in self.columns]
        if len(names) != len(set(names)):
            raise ValueError("column names must be unique")
        ids = [c.attribute for c in self.columns if c.attribute == "native_id"]
        if len(ids) > 1:
            raise ValueError("at most one column may carry the native_id attribute")
        return self


class ExportColumnOut(BaseModel):
    """One column of a staged schema (what the editor renders and PUTs back)."""

    name: str
    description: str = ""
    attribute: str | None = None
    is_entitlement: bool = False
    is_privileged: bool = False


class ExportColumnIn(BaseModel):
    """One column edit. ``name`` identifies the column; only its annotations are editable."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=255)]
    description: str = Field(default="", max_length=2000)
    attribute: Literal[MAPPING_ATTRIBUTES] | None = None  # type: ignore[valid-type]
    is_entitlement: bool = False
    is_privileged: bool = False

    @model_validator(mode="after")
    def _privileged_implies_entitlement(self) -> ExportColumnIn:
        if self.is_privileged and not self.is_entitlement:
            raise ValueError("a privileged column must also be an entitlement column")
        return self


class ExportSchemaUpdate(BaseModel):
    """PUT body: the full column list; names must match the staged schema exactly."""

    model_config = ConfigDict(extra="forbid")

    columns: list[ExportColumnIn] = Field(min_length=1)


class ExportSchemaOut(BaseModel):
    """One staged schema as the API returns it (list and detail)."""

    code: str
    vendor: str
    product: str
    export_name: str
    format: str
    delimiter: str
    docs_url: str
    reviewed_at: str
    confidence: str
    notes: list[Any] = []
    sources: list[Any] = []
    columns: list[ExportColumnOut]
    updated_by: str | None = None
    updated_at: Any = None
    edited: bool = False


class ExportSchemaList(BaseModel):
    items: list[ExportSchemaOut]
    total: int
