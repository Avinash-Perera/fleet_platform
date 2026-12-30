# Milestone 1B — Step 1B.5: WebSocket Hardening, Idempotency, Observability & Live Proofs

Closes out every deferred item from Step 1B.4 (`docs/Step-1B.4/README.md` and `00_gap_audit.md`) to complete Milestone 1B backend core hardening.

## Documents

| Doc | Topic |
|---|---|
| [01_websocket_backpressure_and_lifecycle.md](./01_websocket_backpressure_and_lifecycle.md) | Bounded outbound queues (`4408`), heartbeats + mid-stream revocation (`4401`), per-user caps (`4429`), Origin check (`4403`) |
| [02_idempotency_readyz_and_json_logging.md](./02_idempotency_readyz_and_json_logging.md) | Stripe-style `Idempotency-Key` state machine, `/healthz` vs `/readyz`, chunked body-size cap (`413`), secret-redacting JSON logs |
| [03_skip_locked_and_explain_analyze_proof.md](./03_skip_locked_and_explain_analyze_proof.md) | Live 50-client `SKIP LOCKED` proof, `EXPLAIN (ANALYZE, FORMAT JSON)` partial-index check, cross-worker Redis Pub/Sub proof |

## Architecture Additions

```text
src/fleetpulse/
├── config.py                                 # + body limit, allowed_hosts, idempotency TTL, WS bounds, readiness timeout
├── domain/interfaces/async_cache_provider.py # + atomic put_if_absent(key, value, ttl)
├── schemas/_common.py                        # removed str_strip_whitespace from RESPONSE_CONFIG
├── repositories/redis_cache_provider.py      # SET ... NX EX / locked put_if_absent
├── services/
│   ├── idempotency_service.py                # pure-Python Idempotency-Key state machine
│   └── jwt_auth_service.py                   # + now_timestamp(), extract_token_exp()
├── routers/
│   ├── body_limit_middleware.py              # pure ASGI Content-Length + chunked body cap (413)
│   ├── logging_middleware.py                 # JsonLogFormatter, secret redaction, AccessLogMiddleware
│   ├── health_router.py                      # /healthz (liveness) & /readyz (bounded readiness)
│   ├── trace_context.py                      # + user_id ContextVar helpers
│   ├── dependencies.py                       # + RequestUnitOfWork.on_rollback, get_idempotency_service
│   ├── parcel_router.py                      # optional Idempotency-Key on POST /api/v1/parcels
│   ├── dispatch_router.py                    # optional Idempotency-Key on POST /api/v1/zones/{zone_id}/claim
│   └── ws_router.py                          # Origin (4403), cap (4429), bounded queue (4408), heartbeat/revocation (4401)
└── main.py                                   # middleware stack + TrustedHostMiddleware + ws_active_connections
tests/
├── unit/routers/
│   ├── test_observability_and_middleware.py
│   ├── test_idempotency.py
│   └── test_websocket.py                     # extended with 4408, 4429, 4403, heartbeat & mid-stream 4401
└── integration/
    ├── conftest.py                           # auto-skips cleanly when Postgres/Redis are unreachable
    ├── test_postgres_skip_locked.py          # 50-client proof, EXPLAIN ANALYZE index proof, concurrent keyset walk
    └── test_redis_pubsub_fanout.py           # 2-worker Pub/Sub fan-out + concurrent GETDEL ticket test
```

`src/fleetpulse/dsa_core/` remains untouched.

## Running the Live Integration Proofs

```bash
# 1. Start PostgreSQL 16 + Redis 7
docker compose -f infra/docker-compose.dev.yml up -d

# 2. Apply migrations (0001 -> 0002)
uv run alembic upgrade head

# 3. Run the live integration suite (50-client SKIP LOCKED, EXPLAIN ANALYZE, 2-worker Redis Pub/Sub)
uv run pytest -v -m integration
```

## Deviations

1. **Atomic `put_if_absent` on `AsyncCacheProvider`:** Added `SET ... NX EX` (Redis) and a locked check-and-set (in-memory) so concurrent requests sharing an `Idempotency-Key` cannot race past the `IN_FLIGHT` lock.
2. **Rollback cleanup queue (`RequestUnitOfWork.on_rollback`):** Added alongside `post_commit` so a failed/rolled-back handler clears its `IN_FLIGHT` idempotency marker while committed handlers transition it to `COMPLETED` post-commit.
3. **WS ticket `exp` claim:** Added the JWT's `exp` Unix timestamp to the cached WS ticket payload so connected sockets can detect token expiry mid-stream on every heartbeat tick.

## Quality Gate

```text
$ uv run ruff check . && uv run ruff format --check . && uv run mypy src tests scripts && uv run pytest -v
All checks passed!
127 files already formatted
Success: no issues found in 101 source files
================== 373 passed, 5 skipped, 1 warning in 4.00s ===================

$ uv run pytest -v -m integration
================ 5 skipped, 373 deselected, 1 warning in 0.37s =================
# Skipped cleanly: PostgreSQL / Redis not running in this offline sandbox.
```

