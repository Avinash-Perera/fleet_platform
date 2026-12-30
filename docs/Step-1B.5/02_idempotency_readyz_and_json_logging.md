# 02 — Idempotency, `/readyz`, Body Caps & Structured JSON Logging

Sources: `services/idempotency_service.py`, `routers/health_router.py`, `routers/body_limit_middleware.py`, `routers/logging_middleware.py`.

## Stripe-Style `Idempotency-Key` State Machine

Mobile dispatch clients retry `POST /api/v1/parcels` and `POST /api/v1/zones/{zone_id}/claim` over flaky cellular links. Without idempotency, a retried claim assigns a **second** parcel to the driver.

Cache key (scoped per actor, method, and path):
```text
idem:{user_id}:{METHOD}:{path}:{Idempotency-Key}
```

State transitions:
1. **Acquire (`put_if_absent` / `SET ... NX EX`):**
   - Stores `{"request_sha256": "...", "state": "IN_FLIGHT", "status_code": null, "response_body": null}` with TTL `idempotency_ttl_seconds` (`86400s`).
2. **If already exists:**
   - Different `request_sha256` → **`409 Conflict`** (prevents accidental key reuse with a mutated payload).
   - `state == "IN_FLIGHT"` → **`409 Conflict`** (concurrent duplicate while first request is still running).
   - `state == "COMPLETED"` → replay exact stored `status_code` + JSON body with header **`Idempotent-Replayed: true`**, zero DB writes.
3. **Completion / Rollback:**
   - On DB commit (`uow.post_commit`) → overwrite with `state = "COMPLETED"` + response payload.
   - On exception / rollback (`uow.on_rollback`) → `DELETE` the `IN_FLIGHT` key so the client can safely retry.

## Liveness (`/healthz`) vs Readiness (`/readyz`)
- **`GET /healthz` (Liveness):** Zero external dependencies. Returns `200 {"status":"ok"}`. If Postgres or Redis blips, orchestrators must **not** restart healthy API containers (that causes thundering-herd restart storms).
- **`GET /readyz` (Readiness):** Runs bounded `SELECT 1` (DB) and `PING` (Redis) probes inside `asyncio.wait_for(..., readiness_timeout_seconds)`. Returns `200 {"status":"ready","checks":{"database":"ok","cache":"ok"}}`, or `503 application/problem+json` so load balancers stop routing traffic until dependencies recover.

## Chunked Request Body-Size Limit (`413`)
Attackers can omit `Content-Length` and send `Transfer-Encoding: chunked` payloads to exhaust worker memory. `BodySizeLimitMiddleware` enforces `max_request_body_bytes` (default `1 MiB`) in **both** places:
- Immediately on `Content-Length > max_request_body_bytes`.
- Incrementally across every streamed `http.request` chunk inside a wrapped `receive()` callable.

When `allowed_hosts` is configured, Starlette's `TrustedHostMiddleware` also defends against HTTP Host-header attacks.

## Structured JSON Logging & Secret Redaction
- `TraceContextMiddleware` initializes both `trace_id` and `user_id` `ContextVar`s per request (resetting in `finally:`).
- `JsonLogFormatter` emits single-line JSON (`timestamp`, `level`, `logger`, `message`, `trace_id`, `user_id`, and safe HTTP extras) while scrubbing `?ticket=...`, `Bearer <jwt>`, `Authorization`, `password`, and `secret` values to `[REDACTED]`.
- `AccessLogMiddleware` logs every HTTP request's `method`, redacted `path`, `status_code`, `duration_ms`, `trace_id`, and `user_id`.

