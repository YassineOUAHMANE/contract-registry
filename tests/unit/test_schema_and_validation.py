from __future__ import annotations

from typing import Any

import pytest

from contract_registry.domain.errors import InvalidSchemaError
from contract_registry.domain.schema import FieldType, Schema
from contract_registry.domain.validation import (
    MAX_REPORTED_VIOLATIONS,
    check_value,
    validate_records,
)


def schema(*fields: dict[str, Any]) -> Schema:
    return Schema.from_dict({"fields": list(fields)})


ORDERS = schema(
    {"name": "order_id", "type": "string"},
    {"name": "amount", "type": "int"},
    {"name": "coupon", "type": "string", "nullable": True},
    {"name": "channel", "type": "string", "default": "web"},
    {"name": "created_at", "type": "timestamp"},
)


class TestSchema:
    def test_round_trip(self) -> None:
        assert Schema.from_dict(ORDERS.to_dict()) == ORDERS

    @pytest.mark.parametrize(
        ("fields", "message"),
        [
            ([], "at least one field"),
            ([{"name": "1bad", "type": "string"}], "invalid field name"),
            ([{"name": "a", "type": "string"}, {"name": "A", "type": "int"}], "duplicate"),
            ([{"name": "a", "type": "uuid"}], "uuid"),
            ([{"name": "a", "type": "int", "default": "x"}], "default expected int"),
            ([{"name": "a", "type": "int", "default": None}], "null default"),
            ([{"type": "int"}], "missing"),
        ],
    )
    def test_rejects_invalid_schemas(self, fields: list[dict[str, Any]], message: str) -> None:
        with pytest.raises(InvalidSchemaError, match=message):
            Schema.from_dict({"fields": fields})

    def test_null_default_is_allowed_on_nullable_fields(self) -> None:
        f = schema({"name": "a", "type": "int", "nullable": True, "default": None}).fields[0]
        assert f.has_default and f.optional

    def test_fingerprint_ignores_descriptions_but_not_contract_changes(self) -> None:
        a = schema({"name": "x", "type": "int"})
        b = schema({"name": "x", "type": "int", "description": "docs only"})
        c = schema({"name": "x", "type": "long"})
        assert a.fingerprint() == b.fingerprint() != c.fingerprint()


class TestCheckValue:
    @pytest.mark.parametrize(
        ("ftype", "value"),
        [
            (FieldType.INT, 2**31 - 1),
            (FieldType.LONG, 2**40),
            (FieldType.DOUBLE, 1),
            (FieldType.FLOAT, 1.5),
            (FieldType.BOOLEAN, False),
            (FieldType.DATE, "2026-12-03"),
            (FieldType.TIMESTAMP, "2026-12-03T10:00:00Z"),
            (FieldType.TIMESTAMP, "2026-12-03T10:00:00+01:00"),
        ],
    )
    def test_accepts(self, ftype: FieldType, value: Any) -> None:
        assert check_value(ftype, value) is None

    @pytest.mark.parametrize(
        ("ftype", "value"),
        [
            (FieldType.INT, 2**31),  # overflow
            (FieldType.INT, True),  # bool is not an int in a contract
            (FieldType.INT, 1.0),
            (FieldType.DOUBLE, "1.0"),
            (FieldType.STRING, 3),
            (FieldType.DATE, "2026-12-03T10:00:00Z"),
            (FieldType.DATE, "03/12/2026"),
            (FieldType.TIMESTAMP, "2026-12-03T10:00:00"),  # naive
            (FieldType.TIMESTAMP, "2026-12-03"),
            (FieldType.TIMESTAMP, 1764756000),
        ],
    )
    def test_rejects(self, ftype: FieldType, value: Any) -> None:
        assert check_value(ftype, value) is not None


class TestValidateRecords:
    def test_reports_each_violation_with_its_row(self) -> None:
        report = validate_records(
            ORDERS,
            [
                {"order_id": "a", "amount": 10, "created_at": "2026-12-03T10:00:00Z"},
                {"order_id": "b", "amount": "10", "created_at": "2026-12-03T10:00:00Z"},
                {"amount": 3, "coupon": None, "created_at": "2026-12-03T10:00:00Z"},
                {"order_id": None, "amount": 1, "created_at": "2026-12-03T10:00:00Z"},
            ],
        )
        assert (report.total, report.invalid_rows, report.valid) == (4, 3, False)
        assert [(v.row, v.field) for v in report.violations] == [
            (1, "amount"),
            (2, "order_id"),
            (3, "order_id"),
        ]

    def test_strict_mode_rejects_unknown_fields(self) -> None:
        rec = {"order_id": "a", "amount": 1, "created_at": "2026-12-03T10:00:00Z", "x": 1}
        assert validate_records(ORDERS, [rec]).valid
        strict = validate_records(ORDERS, [rec], strict=True)
        assert strict.violations[0].error == "unexpected field"

    def test_violations_are_truncated(self) -> None:
        report = validate_records(ORDERS, [{}] * 100)
        assert report.invalid_rows == 100
        assert len(report.violations) == MAX_REPORTED_VIOLATIONS
        assert report.truncated
