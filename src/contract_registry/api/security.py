"""API-key authentication with scopes: read < write < admin."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader

from contract_registry.adapters.db import unit_of_work
from contract_registry.adapters.sql_repository import SqlApiKeyRepository
from contract_registry.application.ports import ApiKey
from contract_registry.application.service import ApiKeyService

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

IMPLIED = {"admin": {"admin", "write", "read"}, "write": {"write", "read"}, "read": {"read"}}
ANONYMOUS = ApiKey(id=0, name="anonymous", scopes=frozenset({"admin"}))


def granted(key: ApiKey) -> set[str]:
    return set().union(*(IMPLIED[s] for s in key.scopes if s in IMPLIED))


def require(scope: str) -> Callable[..., ApiKey]:
    def dependency(request: Request, raw: str | None = Depends(api_key_header)) -> ApiKey:
        if not request.app.state.settings.auth_enabled:
            return ANONYMOUS
        if not raw:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "missing X-API-Key header",
                headers={"WWW-Authenticate": "ApiKey"},
            )
        with unit_of_work(request.app.state.session_factory) as session:
            key = ApiKeyService(SqlApiKeyRepository(session)).authenticate(raw)
        if key is None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "invalid or revoked API key",
                headers={"WWW-Authenticate": "ApiKey"},
            )
        if scope not in granted(key):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"this key lacks the '{scope}' scope")
        return key

    return dependency
