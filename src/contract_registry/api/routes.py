from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from contract_registry.adapters.db import unit_of_work
from contract_registry.adapters.sql_repository import SqlContractRepository
from contract_registry.api.observability import Metrics
from contract_registry.api.schemas import (
    CompatibilityOut,
    ConfigIn,
    IssueOut,
    RegisterRequest,
    RegisterResponse,
    SchemaIn,
    SubjectOut,
    ValidateOut,
    ValidateRequest,
    VersionOut,
)
from contract_registry.api.security import require
from contract_registry.application.ports import ApiKey
from contract_registry.application.service import RegistryService
from contract_registry.domain.errors import IncompatibleSchemaError

SubjectName = Annotated[
    str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$", examples=["orders.created"])
]
VersionRef = Annotated[str, Path(pattern=r"^(latest|[1-9][0-9]*)$", examples=["latest", "3"])]
Reader = Annotated[ApiKey, Depends(require("read"))]
Writer = Annotated[ApiKey, Depends(require("write"))]
Admin = Annotated[ApiKey, Depends(require("admin"))]

ops = APIRouter(tags=["operations"])
api = APIRouter(prefix="/subjects", tags=["contracts"])


@contextmanager
def registry(request: Request) -> Iterator[RegistryService]:
    """Explicit transaction boundary: commit when the block succeeds, roll back otherwise."""
    with unit_of_work(request.app.state.session_factory) as session:
        yield RegistryService(
            SqlContractRepository(session), request.app.state.settings.default_compatibility
        )


def _metrics(request: Request) -> Metrics:
    metrics: Metrics = request.app.state.metrics
    return metrics


def _version(ref: str) -> int | str:
    return "latest" if ref == "latest" else int(ref)


# --- operations -----------------------------------------------------------------------
@ops.get("/healthz", summary="Liveness probe")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@ops.get("/readyz", summary="Readiness probe (database reachable)")
def readyz(request: Request) -> dict[str, str]:
    try:
        with unit_of_work(request.app.state.session_factory) as session:
            session.execute(text("select 1"))
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return {"status": "ready"}


@ops.get("/metrics", summary="Prometheus metrics", response_class=Response)
def metrics(request: Request) -> Response:
    return Response(generate_latest(_metrics(request).registry), media_type=CONTENT_TYPE_LATEST)


# --- contracts ------------------------------------------------------------------------
@api.get("", response_model=list[SubjectOut])
def list_subjects(
    request: Request,
    _: Reader,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SubjectOut]:
    with registry(request) as reg:
        return [SubjectOut.of(s) for s in reg.list_subjects(limit, offset)]


@api.get("/{subject}", response_model=SubjectOut)
def get_subject(request: Request, subject: SubjectName, _: Reader) -> SubjectOut:
    with registry(request) as reg:
        return SubjectOut.of(reg.subject(subject))


@api.post(
    "/{subject}/versions",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Identical schema already registered (idempotent)"},
        409: {"description": "Schema breaks the subject's compatibility rules"},
    },
)
def register_version(
    request: Request, response: Response, subject: SubjectName, body: RegisterRequest, _: Writer
) -> RegisterResponse:
    metrics = _metrics(request)
    try:
        with registry(request) as reg:
            result = reg.register(
                subject, body.to_domain(), owner=body.owner, description=body.description
            )
    except IncompatibleSchemaError:
        metrics.registrations.labels("rejected").inc()
        raise
    metrics.registrations.labels("created" if result.created else "unchanged").inc()
    if not result.created:
        response.status_code = status.HTTP_200_OK
    else:
        response.headers["Location"] = f"/subjects/{subject}/versions/{result.version.version}"
    return RegisterResponse(**VersionOut.of(result.version).model_dump(), created=result.created)


@api.get("/{subject}/versions", response_model=list[int])
def list_versions(request: Request, subject: SubjectName, _: Reader) -> list[int]:
    with registry(request) as reg:
        return [v.version for v in reg.versions(subject)]


@api.get("/{subject}/versions/{version}", response_model=VersionOut)
def get_version(
    request: Request, subject: SubjectName, version: VersionRef, _: Reader
) -> VersionOut:
    with registry(request) as reg:
        return VersionOut.of(reg.version(subject, _version(version)))


@api.post("/{subject}/compatibility", response_model=CompatibilityOut)
def check_compatibility(
    request: Request, subject: SubjectName, body: SchemaIn, _: Reader
) -> CompatibilityOut:
    """Dry run: would this schema be accepted as the next version?"""
    with registry(request) as reg:
        mode, issues = reg.check(subject, body.to_domain())
    return CompatibilityOut(
        compatible=not issues, mode=mode, issues=[IssueOut.of(i) for i in issues]
    )


@api.put("/{subject}/config", response_model=SubjectOut)
def set_config(request: Request, subject: SubjectName, body: ConfigIn, _: Admin) -> SubjectOut:
    with registry(request) as reg:
        return SubjectOut.of(reg.set_compatibility(subject, body.compatibility))


@api.post("/{subject}/versions/{version}/validate", response_model=ValidateOut)
def validate_records(
    request: Request, subject: SubjectName, version: VersionRef, body: ValidateRequest, _: Reader
) -> ValidateOut:
    limit = request.app.state.settings.max_records_per_validation
    if len(body.records) > limit:
        raise HTTPException(413, f"send at most {limit} records per request")
    with registry(request) as reg:
        sv, report = reg.validate(subject, _version(version), body.records, strict=body.strict)
    counter = _metrics(request).validated_records
    counter.labels("invalid").inc(report.invalid_rows)
    counter.labels("valid").inc(report.total - report.invalid_rows)
    return ValidateOut.of(sv, report)
