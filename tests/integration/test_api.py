"""HTTP-level tests against a real, migrated database (SQLite, and PostgreSQL in CI)."""

from __future__ import annotations

import copy
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import ORDERS_V1

ORDERS_V2: dict[str, Any] = copy.deepcopy(ORDERS_V1)
ORDERS_V2["fields"].append({"name": "currency", "type": "string", "default": "EUR"})
BREAKING: dict[str, Any] = {"fields": [{"name": "order_id", "type": "long"}]}

GOOD_ROW = {"order_id": "o-1", "amount": 1299, "created_at": "2026-12-03T10:00:00Z"}


def register(client: TestClient, headers: dict[str, str], body: dict[str, Any]) -> Any:
    return client.post("/subjects/orders.created/versions", json=body, headers=headers)


class TestAuth:
    def test_missing_key_is_401_problem(self, client: TestClient) -> None:
        r = client.get("/subjects")
        assert r.status_code == 401
        assert r.headers["content-type"] == "application/problem+json"
        assert r.headers["www-authenticate"] == "ApiKey"
        assert r.json()["detail"] == "missing X-API-Key header"

    def test_unknown_key_is_401(self, client: TestClient) -> None:
        r = client.get("/subjects", headers={"X-API-Key": "crk_forged"})
        assert r.status_code == 401

    def test_read_key_cannot_write(self, client: TestClient, reader: dict[str, str]) -> None:
        r = register(client, reader, ORDERS_V1)
        assert r.status_code == 403
        assert "write" in r.json()["detail"]

    def test_write_key_cannot_change_config(
        self, client: TestClient, writer: dict[str, str]
    ) -> None:
        register(client, writer, ORDERS_V1)
        r = client.put(
            "/subjects/orders.created/config", json={"compatibility": "NONE"}, headers=writer
        )
        assert r.status_code == 403

    def test_health_probes_are_public(self, client: TestClient) -> None:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").json() == {"status": "ready"}


class TestLifecycle:
    def test_register_evolve_and_reject(
        self, client: TestClient, writer: dict[str, str], reader: dict[str, str]
    ) -> None:
        r = register(client, writer, {**ORDERS_V1, "owner": "team-checkout"})
        assert r.status_code == 201
        assert r.headers["location"] == "/subjects/orders.created/versions/1"
        assert r.json()["version"] == 1 and r.json()["created"] is True

        again = register(client, writer, ORDERS_V1)
        assert again.status_code == 200 and again.json()["created"] is False

        v2 = register(client, writer, ORDERS_V2)
        assert v2.status_code == 201 and v2.json()["version"] == 2

        rejected = register(client, writer, BREAKING)
        assert rejected.status_code == 409
        problem = rejected.json()
        assert problem["type"].endswith("/incompatible-schema")
        assert problem["mode"] == "BACKWARD"
        assert {"field": "order_id", "kind": "TYPE_CHANGED"}.items() <= problem["issues"][0].items()

        assert client.get("/subjects/orders.created/versions", headers=reader).json() == [1, 2]
        latest = client.get("/subjects/orders.created/versions/latest", headers=reader).json()
        assert latest["version"] == 2
        assert latest["fields"][-1] == {"name": "currency", "type": "string", "default": "EUR"}
        subject = client.get("/subjects/orders.created", headers=reader).json()
        assert subject["owner"] == "team-checkout"

    def test_dry_run_compatibility(
        self, client: TestClient, writer: dict[str, str], reader: dict[str, str]
    ) -> None:
        register(client, writer, ORDERS_V1)
        ok = client.post("/subjects/orders.created/compatibility", json=ORDERS_V2, headers=reader)
        assert ok.json() == {"compatible": True, "mode": "BACKWARD", "issues": []}
        bad = client.post("/subjects/orders.created/compatibility", json=BREAKING, headers=reader)
        assert bad.json()["compatible"] is False
        assert client.get("/subjects/orders.created/versions", headers=reader).json() == [1]

    def test_dry_run_for_a_subject_not_registered_yet(
        self, client: TestClient, reader: dict[str, str]
    ) -> None:
        r = client.post("/subjects/new.topic/compatibility", json=ORDERS_V1, headers=reader)
        assert r.json() == {"compatible": True, "mode": "BACKWARD", "issues": []}
        assert client.get("/subjects/new.topic", headers=reader).status_code == 404

    def test_admin_can_switch_mode(
        self, client: TestClient, writer: dict[str, str], admin: dict[str, str]
    ) -> None:
        register(client, writer, ORDERS_V1)
        r = client.put(
            "/subjects/orders.created/config", json={"compatibility": "NONE"}, headers=admin
        )
        assert r.json()["compatibility"] == "NONE"
        assert register(client, writer, BREAKING).status_code == 201

    def test_not_found_problems(self, client: TestClient, writer: dict[str, str]) -> None:
        r = client.get("/subjects/ghost/versions/latest", headers=writer)
        assert r.status_code == 404 and r.json()["type"].endswith("/subject-not-found")
        register(client, writer, ORDERS_V1)
        r = client.get("/subjects/orders.created/versions/9", headers=writer)
        assert r.status_code == 404 and r.json()["type"].endswith("/version-not-found")

    def test_listing_is_paginated(self, client: TestClient, writer: dict[str, str]) -> None:
        for name in ("c", "a", "b"):
            client.post(f"/subjects/{name}/versions", json=ORDERS_V1, headers=writer)
        r = client.get("/subjects", params={"limit": 2, "offset": 1}, headers=writer)
        assert [s["name"] for s in r.json()] == ["b", "c"]


class TestInputValidation:
    def test_unknown_type_is_a_422_problem(
        self, client: TestClient, writer: dict[str, str]
    ) -> None:
        r = register(client, writer, {"fields": [{"name": "x", "type": "uuid"}]})
        assert r.status_code == 422
        assert r.json()["type"].endswith("/request-validation")
        assert r.json()["errors"][0]["loc"][-1] == "type"

    def test_semantic_schema_errors_are_422(
        self, client: TestClient, writer: dict[str, str]
    ) -> None:
        body = {"fields": [{"name": "x", "type": "int"}, {"name": "X", "type": "int"}]}
        r = register(client, writer, body)
        assert r.status_code == 422 and r.json()["type"].endswith("/invalid-schema")

    def test_bad_subject_name(self, client: TestClient, writer: dict[str, str]) -> None:
        r = client.post("/subjects/-bad name/versions", json=ORDERS_V1, headers=writer)
        assert r.status_code == 422


class TestRecordValidation:
    def test_validate_batch(
        self, client: TestClient, writer: dict[str, str], reader: dict[str, str]
    ) -> None:
        register(client, writer, ORDERS_V1)
        body = {"records": [GOOD_ROW, {**GOOD_ROW, "amount": "12.99"}, {"order_id": "o-3"}]}
        r = client.post(
            "/subjects/orders.created/versions/latest/validate", json=body, headers=reader
        )
        out = r.json()
        assert (out["valid"], out["total"], out["invalid_rows"]) == (False, 3, 2)
        assert {(v["row"], v["field"]) for v in out["violations"]} == {
            (1, "amount"),
            (2, "amount"),
            (2, "created_at"),
        }

    def test_strict_and_limits(
        self, client: TestClient, writer: dict[str, str], settings: Any
    ) -> None:
        register(client, writer, ORDERS_V1)
        url = "/subjects/orders.created/versions/1/validate"
        loose = client.post(url, json={"records": [{**GOOD_ROW, "x": 1}]}, headers=writer)
        assert loose.json()["valid"] is True
        strict = client.post(
            url, json={"records": [{**GOOD_ROW, "x": 1}], "strict": True}, headers=writer
        )
        assert strict.json()["violations"] == [
            {"row": 0, "field": "x", "error": "unexpected field"}
        ]

        too_many = {"records": [GOOD_ROW] * (settings.max_records_per_validation + 1)}
        assert client.post(url, json=too_many, headers=writer).status_code == 413


class TestObservability:
    def test_request_id_is_echoed_or_generated(self, client: TestClient) -> None:
        assert (
            client.get("/healthz", headers={"X-Request-ID": "abc"}).headers["x-request-id"] == "abc"
        )
        assert len(client.get("/healthz").headers["x-request-id"]) == 32

    def test_metrics_use_route_templates(self, client: TestClient, writer: dict[str, str]) -> None:
        register(client, writer, ORDERS_V1)
        register(client, writer, ORDERS_V1)
        register(client, writer, BREAKING)
        client.get("/subjects/orders.created/versions/1", headers=writer)
        text = client.get("/metrics").text
        assert 'registry_schema_registrations_total{outcome="created"} 1.0' in text
        assert 'registry_schema_registrations_total{outcome="unchanged"} 1.0' in text
        assert 'registry_schema_registrations_total{outcome="rejected"} 1.0' in text
        assert 'route="/subjects/{subject}/versions/{version}"' in text
        assert "orders.created" not in text  # raw paths would explode label cardinality
