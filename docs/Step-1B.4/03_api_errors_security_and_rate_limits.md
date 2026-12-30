# 03 — API Errors, Security Hardening & Rate Limiting

Sources: `routers/trace_context.py`, `routers/errors.py`, `routers/auth_router.py`, `routers/ws_router.py`, `services/redis_fixed_window_limiter.py`, `services/jwt_auth_service.py`, `config.py`.

## RFC 7807 `application/problem+json`
Every error response shares one strict envelope (`ProblemDetails`):
```json
{
  "type": "about:blank",
  "title": "Too Many Requests",
  "status": 429,
  "detail": "Rate limit exceeded.",
  "trace_id": "trace-abc-123"
}
```
- `AuthenticationError` → `401` with `WWW-Authenticate: Bearer`.
- `AuthorizationError` → `403`.
- `NotFoundError` → `404`.
- `ConflictError` / `DuplicateEmailError` → `409`.
- `InvalidCursorError` → `400`.
- `OptimizationLimitError` / `RequestValidationError` → `422`.
- `RateLimitExceededError` → `429` with `Retry-After`.
- `OptimizationTimeoutError` → `504`.
- `RepositoryError` / unhandled `Exception` → `500` with a generic detail; full stack trace logged server-side with `trace_id`.

`TraceContextMiddleware` accepts an inbound `X-Trace-ID` only if it matches `^[A-Za-z0-9-]{1,64}$` (preventing log/header injection), otherwise generates a UUID4, binds it to a `ContextVar`, and echoes it on every response.

## 404 Hiding (Anti-Enumeration)
On `GET /api/v1/parcels/{parcel_id}` and `GET /api/v1/parcels/{parcel_id}/details`, missing parcels and cross-zone unauthorized reads **both** raise `NotFoundError("Parcel not found.")`, producing byte-identical `404` `application/problem+json` bodies (while logging the authorization denial internally for audit). Attackers cannot probe parcel IDs across zones.

## Multi-Worker Distributed Fixed-Window Rate Limiter
The Day 1 `SlidingWindowRateLimiter` (`dsa_core/sliding_window_limiter.py`) stays unchanged for single-process algorithmic precision. In a multi-worker FastAPI deployment, in-process deques split the quota across N workers (`N × limit`).

`FixedWindowRateLimiter` stores one shared counter per `(key, window_index)` in Redis:
```text
rl:{key}:{floor(now / window_seconds)}
```
Using `MULTI/EXEC` (`INCR` + `EXPIRE ... NX`), increment and TTL creation are atomic so a worker crash can never leave an immortal counter. Keys:
- Login: `login:{client_ip}:{email_lower}`
- General API: `api:{user_id}`
- Triage: `triage:{user_id}`

Trade-off: a fixed window permits a brief boundary burst (up to `2 × limit` straddling a window edge), in exchange for O(1) memory per key, zero Lua complexity, and guaranteed cross-worker consistency.

## Non-Blocking Argon2id & Dual Revocation
- `JwtAuthService.hash_password_async` and `verify_password_async` offload Argon2id via `asyncio.to_thread(...)` so the event loop stays responsive to concurrent HTTP/WebSocket traffic during logins.
- A module-level `_DUMMY_HASH` is computed once at import time so unknown emails still cost one Argon2 verify without blocking `__init__`.
- **Per-token revocation:** `POST /api/v1/auth/logout` denylists both `revoked:jti:{jti}` and `revoked:jti_hash:{sha256(jti)}` for the token's remaining TTL.
- **User-level revocation:** `revoke_all_for_user(user_id)` sets `user_revoked_after:{user_id} = now`; any token (or WS ticket) with `iat <= revoked_after` is rejected immediately.

## Single-Use WebSocket Tickets
Browsers cannot attach arbitrary `Authorization` headers to the native `WebSocket` constructor, and putting long-lived JWTs in URL query strings leaks them into proxy/access logs. Instead:
1. Authenticated client calls `POST /api/v1/auth/ws-ticket` (Bearer JWT).
2. Server stores an opaque random ticket under `ws_ticket:{ticket}` for **30 seconds** holding `{user_id, jti_hash, role, zones, scopes, iat}` (never the raw JWT or raw `jti`).
3. Client connects to `/ws/dispatch/{zone_id}?ticket=...`.
4. Before `websocket.accept()`, the server atomically consumes the ticket via `cache.pop(...)` (`GETDEL` on Redis), checks both `jti_hash` and `user_revoked_after` revocation (closing with `4401` on failure), and checks zone ABAC (closing with `4403` on failure).
5. Replayed tickets always fail with `4401` even under concurrent connection races.

