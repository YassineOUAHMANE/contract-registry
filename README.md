# contract-registry

[![CI](https://github.com/YassineOUAHMANE/contract-registry/actions/workflows/ci.yml/badge.svg)](https://github.com/YassineOUAHMANE/contract-registry/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/db-PostgreSQL%2016-4169E1?logo=postgresql&logoColor=white)
![mypy](https://img.shields.io/badge/types-mypy%20strict-2A6DB2)

A **data-contract registry**: a small, production-style REST service where producers
register versioned schemas for the datasets and events they publish. The registry
**refuses any change that would break a consumer**. It is the same idea as Confluent Schema
Registry, applied to tables and pipelines.

```
producer CI  ──POST schema──▶  registry  ──409 + reasons──▶  "customer_id is required but
                                   │                           v2 data does not have it"
pipeline     ──POST records──▶     └──▶ row-level violations before the data ships
```

## Why

Most broken dashboards trace back to an upstream change nobody announced: a renamed column,
an `int` that became a `string`, a field that started arriving `null`. A contract registry
turns those changes into a failed check in the producer's CI instead of an incident
downstream.

## Features

- **Versioned schemas per subject.** Registration is idempotent (same schema = same
  version, compared by fingerprint), and versions are contiguous and immutable.
- **7 compatibility modes:** `BACKWARD`, `FORWARD`, `FULL`, their `_TRANSITIVE` variants,
  and `NONE`. Each rejection lists every issue: field, kind, the version it conflicts
  with, and how to fix it.
- **Type promotions** (`int → long → float/double`, `float → double`) and nullability rules.
- **Dry-run endpoint** for CI (`POST /subjects/{s}/compatibility`). It also answers for a
  subject that is not registered yet, so the same CI step works for brand-new schemas.
- **Record validation** against any version, with row-level violations and a strict mode
  for unknown fields. Timestamps must carry a UTC offset.
- **API keys with scopes** (`read < write < admin`). Only a SHA-256 hash of each key is stored.
- **RFC 9457 problem responses** for every error.
- **Ops endpoints:** `/healthz`, `/readyz` (database ping), Prometheus `/metrics` labelled by
  route template, JSON logs with request IDs.

## Architecture

Hexagonal ("ports and adapters"): the compatibility rules are pure Python with no
framework or I/O, so they are fast to test, property-test and reuse.

```mermaid
flowchart LR
    subgraph api["api/ (FastAPI)"]
        R[routes] --> S[security: API keys + scopes]
        R --> O[observability: request id, JSON logs, metrics]
    end
    subgraph app["application/"]
        SVC[RegistryService<br/>ApiKeyService]
        P{{ports: repository protocols}}
    end
    subgraph domain["domain/ (pure)"]
        SC[Schema + fingerprint]
        CO[compatibility rules]
        VA[record validation]
    end
    subgraph adapters["adapters/"]
        SQL[(SQLAlchemy 2.0<br/>PostgreSQL / SQLite)]
        MEM[(in-memory<br/>for unit tests)]
    end
    R --> SVC --> domain
    SVC --> P
    SQL -.implements.-> P
    MEM -.implements.-> P
```

## Quickstart

```bash
make up                                   # PostgreSQL + migrations + API on :8000
docker compose exec api contract-registry create-api-key --name me --scopes admin
open http://localhost:8000/docs           # interactive OpenAPI docs
```

Or locally on SQLite: `make install && make run`, then `make key`.

### A session

```bash
# v1
curl -X POST localhost:8000/subjects/orders.created/versions -H "X-API-Key: $KEY" \
  -H 'Content-Type: application/json' -d '{
    "owner": "team-checkout",
    "fields": [
      {"name": "order_id",     "type": "string"},
      {"name": "amount_cents", "type": "int"},
      {"name": "created_at",   "type": "timestamp"}]}'
# 201  {"subject":"orders.created","version":1,"created":true,...}

# v2: widen int -> long, add a field with a default  ->  201, version 2
# v3: add a required field                           ->  409
```

```json
{
  "type": "/problems/incompatible-schema",
  "title": "Incompatible schema",
  "status": 409,
  "detail": "schema is not BACKWARD compatible (1 issue(s))",
  "mode": "BACKWARD",
  "issues": [{
    "direction": "backward",
    "field": "customer_id",
    "kind": "MISSING_FIELD_WITHOUT_DEFAULT",
    "message": "reader requires 'customer_id' but the writer does not produce it; make it nullable or give it a default",
    "against_version": 2
  }]
}
```

```bash
# validate a batch before publishing it
curl -X POST localhost:8000/subjects/orders.created/versions/latest/validate ... \
  -d '{"records": [{"order_id":"o-2","amount_cents":"12.99","created_at":"2026-12-03 10:00"}]}'
# {"valid":false,"invalid_rows":1,"violations":[
#   {"row":0,"field":"amount_cents","error":"expected long, got str '12.99'"},
#   {"row":0,"field":"created_at","error":"expected timestamp, got str '2026-12-03 10:00'"}]}
```

## API

| Method | Path | Scope | |
|---|---|---|---|
| `POST` | `/subjects/{subject}/versions` | write | register (201 new, 200 unchanged, 409 incompatible) |
| `GET` | `/subjects/{subject}/versions` | read | list version numbers |
| `GET` | `/subjects/{subject}/versions/{n\|latest}` | read | fetch a version |
| `POST` | `/subjects/{subject}/compatibility` | read | dry-run check for CI |
| `POST` | `/subjects/{subject}/versions/{n\|latest}/validate` | read | validate records |
| `PUT` | `/subjects/{subject}/config` | admin | set the compatibility mode |
| `GET` | `/subjects`, `/subjects/{subject}` | read | browse (paginated) |
| `GET` | `/healthz`, `/readyz`, `/metrics` | public | probes and Prometheus |

## How compatibility is decided

Every mode reduces to one function: *can a reader on schema R decode data written with
schema W?* `BACKWARD` asks it with R = new and W = old, `FORWARD` with the roles swapped,
`FULL` asks both, and the transitive modes ask it against every previous version.

| Change | BACKWARD | FORWARD |
|---|:-:|:-:|
| add a nullable field, or a field with a default | ✅ | ✅ |
| add a required field | ❌ | ✅ |
| remove a required field | ✅ | ❌ |
| widen a type (`int → long`) | ✅ | ❌ |
| change a type (`string → int`) | ❌ | ❌ |
| make a field nullable | ✅ | ❌ |

## Engineering decisions

- **Concurrency.** Registrations lock the subject row (`SELECT … FOR UPDATE`), so concurrent
  producers get contiguous version numbers. The race to create a new subject is resolved
  with a savepoint. A test fires 16 parallel registrations at PostgreSQL and checks the
  versions have no gaps or duplicates.
- **Explicit transactions.** Each request runs in one unit of work that commits on success
  and rolls back on any error. Nothing is committed after the response is sent.
- **Migrations are tested.** A test diffs the Alembic-migrated database against the ORM
  models, so schema drift fails CI.
- **Bounded metric labels.** Metrics use route templates (`/subjects/{subject}/…`), never
  raw paths, so the number of label values cannot grow with the number of subjects.
- **Contract-first errors.** Domain errors map one-to-one to problem types, so clients can
  branch on `type` instead of parsing messages.

## Testing

```bash
make lint typecheck    # ruff (incl. bandit rules) + mypy --strict
make test              # 101 tests, ~98% branch coverage (90% enforced)
TEST_POSTGRES_URL=postgresql+psycopg://user@localhost/db make test   # same suite on PostgreSQL
```

- **Unit tests:** domain rules (table-driven), plus Hypothesis property tests. For example,
  BACKWARD(a, b) ≡ FORWARD(b, a), every schema is FULL-compatible with itself, and type
  promotions are transitive.
- **Integration tests:** every endpoint through HTTP against a migrated database,
  parametrized over SQLite and PostgreSQL. CI runs PostgreSQL 16 as a service container.
- **CI pipeline:** lint and types → tests → Docker build. Version tags (`v*`) publish the
  image to GHCR.

Dependency versions are pinned in `constraints.txt` (used by `make install`, CI and the Docker
image); `make lock` re-resolves it after a change to `pyproject.toml`.

## Project layout

```
src/contract_registry/
├── domain/          # schema, compatibility, validation (pure)
├── application/     # use cases + repository ports
├── adapters/        # SQLAlchemy models/repositories, in-memory repos, engine
├── api/             # FastAPI app factory, routes, DTOs, auth, observability
├── migrations/      # Alembic (shipped inside the package)
└── cli.py           # migrate, create-api-key
```

## Roadmap

- Nested types (records, arrays, maps) and field aliases for renames
- Key revocation and expiry endpoints, plus OIDC for humans
- A GitHub Action that runs the dry-run check on every pull request touching a schema

## License

MIT
