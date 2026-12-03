"""HTTP request/response models (DTOs). Kept separate from the domain on purpose."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from contract_registry.application.ports import SchemaVersion, Subject
from contract_registry.domain.compatibility import CompatibilityMode, Incompatibility
from contract_registry.domain.schema import FieldType, Schema
from contract_registry.domain.validation import ValidationReport


class FieldIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(examples=["order_id"])
    type: FieldType
    nullable: bool = False
    default: Any = None
    description: str | None = None

    def as_dict(self) -> dict[str, Any]:
        # `default: null` and "no default" are different contracts: keep the distinction.
        return self.model_dump(exclude_unset=True, mode="json")


class SchemaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[FieldIn] = Field(min_length=1)

    def to_domain(self) -> Schema:
        return Schema.from_dict({"fields": [f.as_dict() for f in self.fields]})


class RegisterRequest(SchemaIn):
    owner: str | None = Field(default=None, max_length=255, examples=["team-payments"])
    description: str | None = None


class VersionOut(BaseModel):
    subject: str
    version: int
    fingerprint: str
    created_at: datetime
    fields: list[dict[str, Any]]

    @classmethod
    def of(cls, v: SchemaVersion) -> VersionOut:
        return cls(
            subject=v.subject,
            version=v.version,
            fingerprint=v.fingerprint,
            created_at=v.created_at,
            fields=v.schema.to_dict()["fields"],
        )


class RegisterResponse(VersionOut):
    created: bool


class SubjectOut(BaseModel):
    name: str
    compatibility: CompatibilityMode
    owner: str | None
    description: str | None
    created_at: datetime

    @classmethod
    def of(cls, s: Subject) -> SubjectOut:
        return cls(
            name=s.name,
            compatibility=s.compatibility,
            owner=s.owner,
            description=s.description,
            created_at=s.created_at,
        )


class IssueOut(BaseModel):
    direction: str
    field: str
    kind: str
    message: str
    against_version: int | None

    @classmethod
    def of(cls, i: Incompatibility) -> IssueOut:
        return cls(
            direction=i.direction,
            field=i.field,
            kind=i.kind.value,
            message=i.message,
            against_version=i.against_version,
        )


class CompatibilityOut(BaseModel):
    compatible: bool
    mode: CompatibilityMode
    issues: list[IssueOut]


class ConfigIn(BaseModel):
    compatibility: CompatibilityMode


class ValidateRequest(BaseModel):
    records: list[dict[str, Any]] = Field(min_length=1)
    strict: bool = Field(default=False, description="Also reject fields not in the contract")


class ViolationOut(BaseModel):
    row: int
    field: str
    error: str


class ValidateOut(BaseModel):
    subject: str
    version: int
    valid: bool
    total: int
    invalid_rows: int
    violations: list[ViolationOut]
    truncated: bool

    @classmethod
    def of(cls, v: SchemaVersion, r: ValidationReport) -> ValidateOut:
        return cls(
            subject=v.subject,
            version=v.version,
            valid=r.valid,
            total=r.total,
            invalid_rows=r.invalid_rows,
            violations=[
                ViolationOut(row=x.row, field=x.field, error=x.error) for x in r.violations
            ],
            truncated=r.truncated,
        )
