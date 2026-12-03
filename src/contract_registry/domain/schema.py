"""Schema value objects. Pure Python: no I/O, no framework."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from contract_registry.domain.errors import InvalidSchemaError

FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
MAX_FIELDS = 500


class FieldType(StrEnum):
    STRING = "string"
    BOOLEAN = "boolean"
    INT = "int"  # 32-bit signed
    LONG = "long"  # 64-bit signed
    FLOAT = "float"
    DOUBLE = "double"
    DATE = "date"  # ISO 8601 calendar date
    TIMESTAMP = "timestamp"  # ISO 8601 date-time with offset


# Widening conversions a reader may apply to a writer's value (Avro-style promotions).
PROMOTIONS: dict[FieldType, frozenset[FieldType]] = {
    FieldType.INT: frozenset({FieldType.LONG, FieldType.FLOAT, FieldType.DOUBLE}),
    FieldType.LONG: frozenset({FieldType.FLOAT, FieldType.DOUBLE}),
    FieldType.FLOAT: frozenset({FieldType.DOUBLE}),
}


def promotable(writer: FieldType, reader: FieldType) -> bool:
    return writer == reader or reader in PROMOTIONS.get(writer, frozenset())


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    type: FieldType
    nullable: bool = False
    default: Any = None
    has_default: bool = False
    description: str | None = None

    @property
    def optional(self) -> bool:
        """A reader can fill this field when the data does not carry it."""
        return self.nullable or self.has_default

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "type": self.type.value}
        if self.nullable:
            out["nullable"] = True
        if self.has_default:
            out["default"] = self.default
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True, slots=True)
class Schema:
    fields: tuple[Field, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.fields:
            raise InvalidSchemaError("a schema needs at least one field")
        if len(self.fields) > MAX_FIELDS:
            raise InvalidSchemaError(f"a schema has at most {MAX_FIELDS} fields")
        seen: set[str] = set()
        for f in self.fields:
            if not FIELD_NAME.match(f.name):
                raise InvalidSchemaError(f"invalid field name {f.name!r}")
            if f.name.lower() in seen:
                raise InvalidSchemaError(f"duplicate field {f.name!r} (names are case-insensitive)")
            seen.add(f.name.lower())
            if f.has_default:
                from contract_registry.domain.validation import check_value

                if f.default is None and not f.nullable:
                    raise InvalidSchemaError(f"field {f.name!r}: null default on non-nullable")
                if f.default is not None and (err := check_value(f.type, f.default)):
                    raise InvalidSchemaError(f"field {f.name!r}: default {err}")

    @property
    def by_name(self) -> dict[str, Field]:
        return {f.name: f for f in self.fields}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Schema:
        try:
            raw_fields = data["fields"]
            fields = tuple(
                Field(
                    name=f["name"],
                    type=FieldType(f["type"]),
                    nullable=bool(f.get("nullable", False)),
                    default=f.get("default"),
                    has_default="default" in f,
                    description=f.get("description"),
                )
                for f in raw_fields
            )
        except (KeyError, TypeError) as exc:
            raise InvalidSchemaError(f"malformed schema: missing {exc}") from exc
        except ValueError as exc:
            raise InvalidSchemaError(str(exc)) from exc
        return cls(fields=fields)

    def to_dict(self) -> dict[str, Any]:
        return {"fields": [f.to_dict() for f in self.fields]}

    def fingerprint(self) -> str:
        """Stable hash of the canonical form. Descriptions do not change the contract."""
        canonical = [
            {k: v for k, v in f.to_dict().items() if k != "description"} for f in self.fields
        ]
        payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()
