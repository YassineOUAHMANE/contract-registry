"""Application factory: `uvicorn contract_registry.api.app:create_app --factory`."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from contract_registry import __version__
from contract_registry.adapters.db import make_engine, make_session_factory
from contract_registry.api import observability
from contract_registry.api.routes import api, ops
from contract_registry.api.schemas import IssueOut
from contract_registry.domain.errors import (
    IncompatibleSchemaError,
    InvalidSchemaError,
    RegistryError,
    SubjectNotFoundError,
    VersionNotFoundError,
)
from contract_registry.settings import Settings, get_settings

PROBLEM_JSON = "application/problem+json"

STATUS_BY_ERROR: dict[type[RegistryError], tuple[int, str]] = {
    InvalidSchemaError: (422, "invalid-schema"),
    SubjectNotFoundError: (status.HTTP_404_NOT_FOUND, "subject-not-found"),
    VersionNotFoundError: (status.HTTP_404_NOT_FOUND, "version-not-found"),
    IncompatibleSchemaError: (status.HTTP_409_CONFLICT, "incompatible-schema"),
}


def problem(
    status_code: int, slug: str, detail: str, request: Request, **extra: Any
) -> JSONResponse:
    """RFC 9457 (ex-7807) problem details."""
    body = {
        "type": f"/problems/{slug}",  # relative URI reference, as RFC 9457 allows
        "title": slug.replace("-", " ").capitalize(),
        "status": status_code,
        "detail": detail,
        "instance": request.url.path,
        **extra,
    }
    return JSONResponse(body, status_code=status_code, media_type=PROBLEM_JSON)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    observability.configure_logging(settings.log_level)

    app = FastAPI(
        title="Contract Registry",
        version=__version__,
        description=(
            "Versioned data contracts with compatibility rules (BACKWARD, FORWARD, FULL and "
            "transitive variants) and record validation, so producers cannot break consumers."
        ),
    )
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.metrics = observability.Metrics()
    observability.install(app, app.state.metrics)

    @app.exception_handler(RegistryError)
    async def registry_error(request: Request, exc: RegistryError) -> JSONResponse:
        code, slug = STATUS_BY_ERROR.get(type(exc), (400, "bad-request"))
        extra: dict[str, Any] = {}
        if isinstance(exc, IncompatibleSchemaError):
            extra = {
                "mode": exc.mode,
                "issues": [IssueOut.of(i).model_dump() for i in exc.incompatibilities],
            }
        return problem(code, slug, str(exc), request, **extra)

    @app.exception_handler(IntegrityError)
    async def integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        return problem(409, "conflict", "concurrent modification, retry the request", request)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        resp = problem(exc.status_code, f"http-{exc.status_code}", str(exc.detail), request)
        for k, v in (exc.headers or {}).items():
            resp.headers[k] = v
        return resp

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return problem(
            422,
            "request-validation",
            "request body or parameters are invalid",
            request,
            errors=errors,
        )

    app.include_router(ops)
    app.include_router(api)
    return app
