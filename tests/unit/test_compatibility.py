from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from contract_registry.domain.compatibility import CompatibilityMode, IssueKind, check
from contract_registry.domain.schema import FIELD_NAME, Field, FieldType, Schema, promotable

M = CompatibilityMode


def schema(*fields: dict[str, Any]) -> Schema:
    return Schema.from_dict({"fields": list(fields)})


BASE = schema({"name": "id", "type": "string"}, {"name": "qty", "type": "int"})


def kinds(new: Schema, old: Schema, mode: CompatibilityMode) -> set[tuple[str, IssueKind]]:
    return {(i.direction, i.kind) for i in check(new, [(1, old)], mode)}


@pytest.mark.parametrize(
    ("change", "backward_ok", "forward_ok"),
    [
        # add an optional field: new readers fill it, old readers ignore it
        (
            [*BASE.to_dict()["fields"], {"name": "note", "type": "string", "nullable": True}],
            True,
            True,
        ),
        (
            [*BASE.to_dict()["fields"], {"name": "src", "type": "string", "default": "web"}],
            True,
            True,
        ),
        # add a required field: new readers cannot read old data
        ([*BASE.to_dict()["fields"], {"name": "src", "type": "string"}], False, True),
        # remove a required field: old readers cannot read new data
        ([{"name": "id", "type": "string"}], True, False),
        # widen int -> long: new readers can read old ints; old readers cannot read longs
        ([{"name": "id", "type": "string"}, {"name": "qty", "type": "long"}], True, False),
        # narrow: string -> int is never compatible
        ([{"name": "id", "type": "int"}, {"name": "qty", "type": "int"}], False, False),
        # relax nullability: new readers accept old non-null data, old readers choke on nulls
        (
            [{"name": "id", "type": "string"}, {"name": "qty", "type": "int", "nullable": True}],
            True,
            False,
        ),
    ],
)
def test_evolution_rules(change: list[dict[str, Any]], backward_ok: bool, forward_ok: bool) -> None:
    new = schema(*change)
    assert (not check(new, [(1, BASE)], M.BACKWARD)) is backward_ok
    assert (not check(new, [(1, BASE)], M.FORWARD)) is forward_ok
    assert (not check(new, [(1, BASE)], M.FULL)) is (backward_ok and forward_ok)
    assert check(new, [(1, BASE)], M.NONE) == []


def test_issues_explain_what_broke() -> None:
    new = schema({"name": "id", "type": "string"}, {"name": "qty", "type": "string"})
    (issue,) = check(new, [(1, BASE)], M.BACKWARD)
    assert issue.field == "qty"
    assert issue.kind is IssueKind.TYPE_CHANGED
    assert issue.against_version == 1
    assert "int" in issue.message and "string" in issue.message


def test_tightening_nullability_is_reported() -> None:
    old = schema({"name": "id", "type": "string", "nullable": True})
    new = schema({"name": "id", "type": "string"})
    assert kinds(new, old, M.BACKWARD) == {("backward", IssueKind.NULLABILITY_TIGHTENED)}


def test_transitive_modes_check_every_previous_version() -> None:
    v1 = schema({"name": "id", "type": "string"}, {"name": "legacy", "type": "int"})
    v2 = schema({"name": "id", "type": "string"})  # dropped `legacy`: backward-compatible
    v3 = schema(
        {"name": "id", "type": "string"}, {"name": "legacy", "type": "string", "nullable": True}
    )
    history = [(1, v1), (2, v2)]
    assert check(v3, history, M.BACKWARD) == []  # fine against v2 alone...
    issues = check(v3, history, M.BACKWARD_TRANSITIVE)  # ...but v1 wrote `legacy` as int
    assert [(i.against_version, i.kind) for i in issues] == [(1, IssueKind.TYPE_CHANGED)]


def test_first_version_is_always_accepted() -> None:
    assert check(BASE, [], M.FULL_TRANSITIVE) == []


# --- property-based tests -------------------------------------------------------------

names = st.from_regex(FIELD_NAME, fullmatch=True).filter(lambda n: len(n) <= 12)


@st.composite
def fields(draw: st.DrawFn, name: str | None = None) -> Field:
    ftype = draw(st.sampled_from(list(FieldType)))
    nullable = draw(st.booleans())
    return Field(name=name or draw(names), type=ftype, nullable=nullable)


@st.composite
def schemas(draw: st.DrawFn) -> Schema:
    unique = draw(st.lists(names, min_size=1, max_size=8, unique_by=str.lower))
    return Schema(fields=tuple(draw(fields(n)) for n in unique))


@given(schemas())
def test_a_schema_is_fully_compatible_with_itself(s: Schema) -> None:
    assert check(s, [(1, s)], M.FULL_TRANSITIVE) == []


@given(schemas(), schemas())
def test_backward_is_forward_with_roles_swapped(a: Schema, b: Schema) -> None:
    backward = {(i.field, i.kind) for i in check(a, [(1, b)], M.BACKWARD)}
    forward = {(i.field, i.kind) for i in check(b, [(1, a)], M.FORWARD)}
    assert backward == forward


@given(schemas(), names)
def test_adding_a_nullable_field_is_always_fully_compatible(s: Schema, name: str) -> None:
    if name.lower() in {f.name.lower() for f in s.fields}:
        return
    evolved = Schema(fields=(*s.fields, Field(name=name, type=FieldType.STRING, nullable=True)))
    assert check(evolved, [(1, s)], M.FULL) == []


@given(
    st.sampled_from(list(FieldType)),
    st.sampled_from(list(FieldType)),
    st.sampled_from(list(FieldType)),
)
def test_promotions_are_reflexive_and_transitive(a: FieldType, b: FieldType, c: FieldType) -> None:
    assert promotable(a, a)
    if promotable(a, b) and promotable(b, c):
        assert promotable(a, c)
