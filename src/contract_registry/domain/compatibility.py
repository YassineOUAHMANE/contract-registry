"""Schema evolution rules.

Everything reduces to one question: *can a reader using schema R decode data written with
schema W?* The compatibility modes are combinations of that question:

=====================  ==========================================================
BACKWARD               consumers on the new schema read data written with the old
FORWARD                consumers on the old schema read data written with the new
FULL                   both
*_TRANSITIVE           same, against every previous version instead of the latest
NONE                   no check
=====================  ==========================================================
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from contract_registry.domain.schema import Schema, promotable


class CompatibilityMode(StrEnum):
    NONE = "NONE"
    BACKWARD = "BACKWARD"
    FORWARD = "FORWARD"
    FULL = "FULL"
    BACKWARD_TRANSITIVE = "BACKWARD_TRANSITIVE"
    FORWARD_TRANSITIVE = "FORWARD_TRANSITIVE"
    FULL_TRANSITIVE = "FULL_TRANSITIVE"

    @property
    def transitive(self) -> bool:
        return self.value.endswith("_TRANSITIVE")

    @property
    def checks_backward(self) -> bool:
        return self.value.startswith(("BACKWARD", "FULL"))

    @property
    def checks_forward(self) -> bool:
        return self.value.startswith(("FORWARD", "FULL"))


class IssueKind(StrEnum):
    MISSING_FIELD_WITHOUT_DEFAULT = "MISSING_FIELD_WITHOUT_DEFAULT"
    TYPE_CHANGED = "TYPE_CHANGED"
    NULLABILITY_TIGHTENED = "NULLABILITY_TIGHTENED"


@dataclass(frozen=True, slots=True)
class Incompatibility:
    direction: str  # "backward" | "forward"
    field: str
    kind: IssueKind
    message: str
    against_version: int | None = None


def reader_issues(reader: Schema, writer: Schema, direction: str) -> list[Incompatibility]:
    """Why a reader on `reader` cannot decode data written with `writer` (empty = it can)."""
    issues: list[Incompatibility] = []
    written = writer.by_name
    for rf in reader.fields:
        wf = written.get(rf.name)
        if wf is None:
            if not rf.optional:
                issues.append(
                    Incompatibility(
                        direction,
                        rf.name,
                        IssueKind.MISSING_FIELD_WITHOUT_DEFAULT,
                        f"reader requires '{rf.name}' but the writer does not produce it; "
                        "make it nullable or give it a default",
                    )
                )
            continue
        if not promotable(wf.type, rf.type):
            issues.append(
                Incompatibility(
                    direction,
                    rf.name,
                    IssueKind.TYPE_CHANGED,
                    f"'{rf.name}' is {wf.type} in the writer and {rf.type} in the reader; "
                    "only widening promotions (int->long->double, float->double) are allowed",
                )
            )
        if wf.nullable and not rf.nullable:
            issues.append(
                Incompatibility(
                    direction,
                    rf.name,
                    IssueKind.NULLABILITY_TIGHTENED,
                    f"'{rf.name}' may be null in the writer but the reader forbids null",
                )
            )
    return issues


def check(
    candidate: Schema,
    previous: Sequence[tuple[int, Schema]],
    mode: CompatibilityMode,
) -> list[Incompatibility]:
    """Check `candidate` against the existing versions (oldest first) under `mode`."""
    if mode is CompatibilityMode.NONE or not previous:
        return []
    targets = previous if mode.transitive else previous[-1:]
    issues: list[Incompatibility] = []
    for version, old in targets:
        found: list[Incompatibility] = []
        if mode.checks_backward:
            found += reader_issues(reader=candidate, writer=old, direction="backward")
        if mode.checks_forward:
            found += reader_issues(reader=old, writer=candidate, direction="forward")
        issues += [
            Incompatibility(i.direction, i.field, i.kind, i.message, against_version=version)
            for i in found
        ]
    return issues
