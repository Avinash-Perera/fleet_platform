# Milestone 1B — Step 1B.4: Hardening, FastAPI HTTP API & Authenticated WebSocket

Fixes every correctness/security gap found in review and Part 0 audit, then exposes the FastAPI HTTP API and a basic single-use-ticket authenticated WebSocket stream. WebSocket backpressure/heartbeats, observability extras, and the live Postgres/Redis 50-client proof are deferred to Step 1B.5.

## Documents

| Doc | Topic |
|---|---|
| [00_gap_audit.md](./00_gap_audit.md) | Part 0 audit of unreviewed modules, severity, and fix/defer disposition |
| [01_unit_of_work_and_after_commit.md](./01_unit_of_work_and_after_commit.md) | Request-scoped UoW, `PostCommitActions`, commit-before-publish, Transactional Outbox upgrade path |
| [02_keyset_pagination_and_indexes.md](./02_keyset_pagination_and_indexes.md) | Offset vs keyset pagination, mixed-direction predicate, partial index `ix_parcels_pending_queue`, `EXPLAIN ANALYZE` |
| [03_api_errors_security_and_rate_limits.md](./03_api_errors_security_and_rate_limits.md) | RFC 7807 `problem+json`, 404 hiding, Redis fixed-window limiter, Argon2 in a thread, revocation, WS tickets |

## Architecture Tree

```text
migrations/versions/
└── 0002_dispatch_hardening.py          # partial sorted index, checks, timestamps, downgrade()
scripts/
└── seed_dev_data.py                    # idempotent dev zones, drivers, 5-role users
src/fleetpulse/
├── config.py                           # non-local JWT secret validator, HS* Literal, pool/rate/optimize settings
├── exceptions.py                       # + NotFoundError, ConflictError, RepositoryError, OptimizationTimeoutError
├── main.py                             # create_app factory, lifespan (engine, Redis, ProcessPoolExecutor), /healthz
├── domain/
│   ├── models/
│   │   ├── parcel_record.py            # ParcelRecord (parcel + status + assigned_driver_id)
│   │   └── parcel_page.py              # ParcelPage (items + next_cursor + has_more)
│   └── interfaces/
│       ├── async_cache_provider.py     # + atomic pop(key)
│       └── dispatch_repository.py      # + zone/driver seed, get_parcel_record, keyset page, zone_ids filter
├── schemas/
│   ├── _common.py                      # + NUL-byte rejection on NonBlankStr
│   ├── auth_schema.py                  # + WsTicketResponse; access_token max_length=4096
│   ├── dispatch_schema.py              # ParcelResponse status/driver, details/zone/driver/CursorPage, WsEvent v1
│   ├── problem_schema.py               # RFC 7807 ProblemDetails
│   └── triage_schema.py                # NUL-byte rejection on IncidentDescription
├── repositories/
│   ├── database.py                     # pool settings + asyncpg server_settings timeouts
│   ├── orm_models.py                   # mirrors migration 0002
│   ├── _mappers.py                     # + parcel_record_to_domain; null-safe user_to_domain
│   ├── postgres_dispatch_repo.py       # SAVEPOINT IntegrityError mapping, keyset SQL, ROW_NUMBER() window query
│   ├── postgres_user_repo.py           # email vs PK conflict distinction, RepositoryError wrapping
│   ├── in_memory_dispatch_repo.py      # exact tie-break tuple, zone/driver checks, keyset page
│   ├── in_memory_user_repo.py          # ConflictError on duplicate user_id
│   ├── redis_cache_provider.py         # GETDEL pop(), RedisError mapping, bounded _deadlines
│   └── redis_event_broadcaster.py      # RedisError mapping, guaranteed pubsub.aclose()
├── services/
│   ├── post_commit.py                  # PostCommitActions collector (never raises after commit)
│   ├── cursor_codec.py                 # versioned base64url JSON cursor + BLAKE2s integrity tag
│   ├── redis_fixed_window_limiter.py   # distributed fixed-window limiter (INCR + EXPIRE NX)
│   ├── auth_policy.py                  # + authorize_ws_subscribe
│   ├── jwt_auth_service.py             # module-level dummy hash, to_thread Argon2, user_revoked_after
│   ├── dispatch_service.py             # 60s TTL, PostCommitActions, 404 hiding, keyset page
│   ├── optimization_service.py         # capacity/parcel/currency caps, Semaphore, wait_for, picklable fn
│   └── triage_rules.py                 # severity floor, parcel_id in fingerprint, cache-fault tolerance
└── routers/
    ├── trace_context.py                # X-Trace-ID ContextVar + pure ASGI middleware
    ├── errors.py                       # RFC 7807 application/problem+json handlers
    ├── dependencies.py                 # RequestUnitOfWork, repo/service providers, Bearer auth, rate limiters
    ├── auth_router.py                  # /token, /logout, /me, /ws-ticket
    ├── parcel_router.py                # POST/GET parcels, /details, keyset GET /zones/{id}/parcels
    ├── dispatch_router.py              # POST /zones/{id}/claim (200/204), GET /zones/pending
    ├── triage_router.py                # POST /triage/incident
    ├── optimize_router.py              # POST /optimize/payload
    └── ws_router.py                    # /ws/dispatch/{zone_id}?ticket=... (4401/4403 pre-accept)
tests/unit/
├── services/test_cursor_and_rate_limiter.py
├── routers/test_http_api_and_uow.py
└── routers/test_websocket.py
```

`src/fleetpulse/dsa_core/` is completely untouched.

## Deviations

1. **Read model for parcel status (`ParcelRecord`):** `Parcel` remains untouched to protect frozen `dsa_core/`. Added immutable `ParcelRecord(parcel, status, assigned_driver_id)` and `ParcelResponse.from_record(...)` so API responses expose `status` and `assigned_driver_id`.
2. **`RepositoryError` and `OptimizationTimeoutError`:** Added two `FleetPulseError` subclasses beyond the spec's `NotFoundError` and `ConflictError` so unexpected SQLAlchemy/Redis failures map cleanly to HTTP 500 (never 400 or leaked driver tracebacks) and optimization timeouts map cleanly to HTTP 504.
3. **`DuplicateEmailError` inheritance:** Changed `DuplicateEmailError` to subclass `ConflictError` (still a subclass of `FleetPulseError`), reflecting HTTP 409 semantics.
4. **Cursor integrity tag:** In addition to JSON version validation (`v == 1`), `cursor_codec.py` includes a keyed BLAKE2s digest (`sig`) and optional `expected_zone_id` check so field-level tampering and cross-zone cursor replay fail with `InvalidCursorError` (`ValueError` → 400).
5. **`TokenResponse.access_token` length:** Replaced `NonBlankStr` (`max_length=256`) with `Field(min_length=1, max_length=4096)` because signed HS256 JWTs with all required claims exceed 256 characters (caught by API tests).
6. **Module-level `_DUMMY_HASH` in `JwtAuthService`:** Moved dummy Argon2id hashing from `__init__` to module import time so instantiating `JwtAuthService` does not block the event loop for 50–100 ms.
7. **Database migrations:** Never run automatically on FastAPI startup. Run `uv run alembic upgrade head` separately before starting `uvicorn`.

## Deferred to Step 1B.5

- WebSocket backpressure (bounded per-subscriber queues / slow-consumer eviction), ping/pong heartbeats, reconnect guidance.
- Observability extras (structured JSON logs, metrics/Prometheus counters, readiness probe hitting Postgres/Redis).
- Live PostgreSQL + Redis 50-client concurrent dispatch & WebSocket fan-out integration test suite (`@pytest.mark.integration`).
- Optional tightening of `RESPONSE_CONFIG.str_strip_whitespace`.

## Run Locally

```bash
# 1. Start PostgreSQL 16 + Redis 7
docker compose -f infra/docker-compose.dev.yml up -d

# 2. Apply schema migrations (0001 -> 0002)
uv run alembic upgrade head

# 3. Seed dev zones, drivers, and 5-role users (idempotent)
uv run python scripts/seed_dev_data.py

# 4. Run the API server
uv run uvicorn fleetpulse.main:create_app --factory --reload --host 0.0.0.0 --port 8000
```

## Quality Gate

```text
$ uv run ruff check . && uv run ruff format --check . && uv run mypy src tests scripts && uv run pytest -v
All checks passed!
114 files already formatted
Success: no issues found in 92 source files
======================== 361 passed, 1 warning in 2.98s ========================

$ uv run alembic upgrade head --sql
# Rendered 0001 -> 0002 offline cleanly (partial sorted index, 4 CHECK constraints, timestamps)
```
