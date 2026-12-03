"""Validate data records against a schema (what a pipeline runs before publishing)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from contract_registry.domain.schema import FieldType, Schema

INT32 = (-(2**31), 2**31 - 1)
INT64 = (-(2**63), 2**63 - 1)
MAX_REPORTED_VIOLATIONS = 100


def check_value(ftype: FieldType, value: Any) -> str | None:
    """Return an error message if `value` is not a valid `ftype`, else None."""
    match ftype:
        case FieldType.STRING:
            ok = isinstance(value, str)
        case FieldType.BOOLEAN:
            ok = isinstance(value, bool)
        case FieldType.INT | FieldType.LONG:
            lo, hi = INT32 if ftype is FieldType.INT else INT64
            if isinstance(value, int) and not isinstance(value, bool):
                if not lo <= value <= hi:
                    return f"{value} is out of range for {ftype}"
                ok = True
            else:
                ok = False
        case FieldType.FLOAT | FieldType.DOUBLE:
            ok = isinstance(value, int | float) and not isinstance(value, bool)
        case FieldType.DATE:
            ok = _parses(value, date.fromisoformat) and "T" not in str(value)
        case FieldType.TIMESTAMP:
            # Naive timestamps are a classic source of silent bugs: require an offset.
            ok = _parses(value, _aware_datetime)
    return None if ok else f"expected {ftype}, got {type(value).__name__} {value!r:.40}"


def _aware_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or "T" not in value:
        raise ValueError("timestamp needs a 'T' separator and a UTC offset")
    return parsed


def _parses(value: Any, parser: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parser(value)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Violation:
    row: int
    field: str
    error: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    total: int
    invalid_rows: int
    violations: list[Violation]
    truncated: bool

    @property
    def valid(self) -> bool:
        return self.invalid_rows == 0


def validate_records(
    schema: Schema, records: Iterable[Mapping[str, Any]], *, strict: bool = False
) -> ValidationReport:
    """Report every row that breaks the contract. `strict` also rejects unknown fields."""
    fields = schema.by_name
    violations: list[Violation] = []
    invalid_rows = total = 0
    for i, record in enumerate(records):
        total += 1
        row: list[Violation] = []
        for f in schema.fields:
            if f.name not in record:
                if not f.optional:
                    row.append(Violation(i, f.name, "required field is missing"))
                continue
            value = record[f.name]
            if value is None:
                if not f.nullable:
                    row.append(Violation(i, f.name, "null is not allowed"))
            elif err := check_value(f.type, value):
                row.append(Violation(i, f.name, err))
        if strict:
            row += [Violation(i, k, "unexpected field") for k in record if k not in fields]
        if row:
            invalid_rows += 1
            violations.extend(row)
    return ValidationReport(
        total=total,
        invalid_rows=invalid_rows,
        violations=violations[:MAX_REPORTED_VIOLATIONS],
        truncated=len(violations) > MAX_REPORTED_VIOLATIONS,
    )
