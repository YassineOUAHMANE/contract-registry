from __future__ import annotations

import pytest

from contract_registry.adapters.memory_repository import (
    InMemoryApiKeyRepository,
    InMemoryContractRepository,
)
from contract_registry.application.service import KEY_PREFIX, ApiKeyService, RegistryService
from contract_registry.domain.compatibility import CompatibilityMode
from contract_registry.domain.errors import (
    IncompatibleSchemaError,
    SubjectNotFoundError,
    VersionNotFoundError,
)
from contract_registry.domain.schema import Schema

V1 = Schema.from_dict({"fields": [{"name": "id", "type": "string"}]})
V2 = Schema.from_dict(
    {"fields": [{"name": "id", "type": "string"}, {"name": "n", "type": "int", "default": 0}]}
)
BREAKING = Schema.from_dict({"fields": [{"name": "id", "type": "int"}]})


@pytest.fixture
def service() -> RegistryService:
    return RegistryService(InMemoryContractRepository(), CompatibilityMode.BACKWARD)


def test_first_registration_creates_subject_and_version_1(service: RegistryService) -> None:
    result = service.register("orders", V1, owner="team-a")
    assert (result.created, result.version.version) == (True, 1)
    assert service.subject("orders").owner == "team-a"
    assert service.subject("orders").compatibility is CompatibilityMode.BACKWARD


def test_registration_is_idempotent(service: RegistryService) -> None:
    first = service.register("orders", V1)
    again = service.register("orders", V1)
    assert again.created is False
    assert again.version == first.version
    assert [v.version for v in service.versions("orders")] == [1]


def test_compatible_versions_increment(service: RegistryService) -> None:
    service.register("orders", V1)
    assert service.register("orders", V2).version.version == 2
    assert service.version("orders", "latest").schema == V2
    assert service.version("orders", 1).schema == V1


def test_incompatible_version_is_rejected_with_reasons(service: RegistryService) -> None:
    service.register("orders", V1)
    with pytest.raises(IncompatibleSchemaError) as exc:
        service.register("orders", BREAKING)
    assert exc.value.mode == "BACKWARD"
    assert exc.value.incompatibilities[0].field == "id"
    assert len(service.versions("orders")) == 1


def test_dry_run_check_does_not_register(service: RegistryService) -> None:
    service.register("orders", V1)
    mode, issues = service.check("orders", BREAKING)
    assert mode is CompatibilityMode.BACKWARD and issues
    assert len(service.versions("orders")) == 1


def test_dry_run_on_a_new_subject_is_compatible(service: RegistryService) -> None:
    mode, issues = service.check("brand-new", V1)
    assert (mode, issues) == (CompatibilityMode.BACKWARD, [])
    with pytest.raises(SubjectNotFoundError):  # the dry run created nothing
        service.subject("brand-new")


def test_mode_none_accepts_anything(service: RegistryService) -> None:
    service.register("orders", V1)
    service.set_compatibility("orders", CompatibilityMode.NONE)
    assert service.register("orders", BREAKING).version.version == 2


def test_lookups_fail_cleanly(service: RegistryService) -> None:
    with pytest.raises(SubjectNotFoundError):
        service.versions("nope")
    with pytest.raises(SubjectNotFoundError):
        service.set_compatibility("nope", CompatibilityMode.FULL)
    service.register("orders", V1)
    with pytest.raises(VersionNotFoundError):
        service.version("orders", 7)


def test_validate_against_latest(service: RegistryService) -> None:
    service.register("orders", V1)
    sv, report = service.validate("orders", "latest", [{"id": "a"}, {"id": 3}])
    assert sv.version == 1
    assert report.invalid_rows == 1


def test_subjects_are_listed_alphabetically(service: RegistryService) -> None:
    for name in ("payments", "orders", "users"):
        service.register(name, V1)
    assert [s.name for s in service.list_subjects(limit=2, offset=1)] == ["payments", "users"]


class TestApiKeys:
    def test_issue_and_authenticate(self) -> None:
        keys = ApiKeyService(InMemoryApiKeyRepository())
        raw, key = keys.issue("ci", ["read", "write"])
        assert raw.startswith(KEY_PREFIX) and len(raw) > 40
        assert keys.authenticate(raw) == key
        assert keys.authenticate(raw + "x") is None
        assert keys.authenticate("not-a-key") is None

    @pytest.mark.parametrize("scopes", [[], ["root"], ["read", "superuser"]])
    def test_rejects_unknown_scopes(self, scopes: list[str]) -> None:
        with pytest.raises(ValueError, match="invalid scopes"):
            ApiKeyService(InMemoryApiKeyRepository()).issue("x", scopes)
