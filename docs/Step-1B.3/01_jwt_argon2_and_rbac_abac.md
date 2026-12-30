# 01 — JWT + Argon2id + `jti` Revocation + Hybrid RBAC/ABAC

Sources: `services/jwt_auth_service.py`, `services/auth_policy.py`.

## How it works
- **Argon2id** (`pwdlib.PasswordHash.recommended()`): memory-hard, so GPU/ASIC cracking is expensive; the random salt and parameters live inside the hash string, so parameters can be upgraded without a schema change. `verify_password` swallows malformed-hash errors and returns `False`.
- **User-enumeration defence**: `authenticate` raises one generic `AuthenticationError("Invalid credentials.")` for unknown email, wrong password and inactive account. For an unknown email it still runs one Argon2 verify against a dummy hash, so response time does not leak which emails exist. Remove that and an attacker can time-probe accounts.
- **Stateless JWT (HS256)**: claims `sub, role, zones, scopes, jti, iat, exp`. Verification pins `algorithms=[settings.jwt_algorithm]` (blocks `alg=none` and HS/RS confusion) and `require`s every claim. `exp` is checked against the injected `clock` (PyJWT's wall-clock checks are disabled) so expiry is deterministic in tests.
- **Revocation**: stateless tokens cannot be recalled, so a logout writes `revoked:jti:{jti}` to `AsyncCacheProvider` with TTL = remaining lifetime; the denylist entry disappears when the token would have expired anyway (bounded memory). `verify_access_token` stays synchronous to satisfy `TokenVerifier`; `verify_active_token` adds the async denylist check.

## Hybrid RBAC + ABAC
| Action | Roles | Attribute check |
|---|---|---|
| parcel create / claim / optimize | ADMIN, DISPATCHER | DISPATCHER needs `zone_id ∈ assigned_zones` |
| parcel read | ADMIN, ANALYST, DISPATCHER, DRIVER | DISPATCHER/DRIVER need zone; ANALYST read-only everywhere |
| triage | ADMIN, DISPATCHER | zone checked if supplied; DRIVER/ANALYST blocked (LLM budget) |

Deny-by-default: `PIPELINE_SERVICE` and zone-less users match nothing. RBAC alone lets a Kandy dispatcher read any Colombo parcel ID (IDOR); the zone attribute closes that. `DispatchService.get_parcel` re-runs ABAC **on cache hits** — otherwise the cache is an authorization bypass.

## SSE interview points
- Why Argon2id over bcrypt? Memory-hardness; tunable; side-channel resistant (id variant).
- Why generic errors + dummy hash? Enumeration and timing oracles.
- JWT downsides? No revocation → short TTL + `jti` denylist.
- Why check authorization after fetching? Need the resource's zone; return `None` for missing IDs (note: this still distinguishes "missing" from "forbidden"; routers may map both to 404).
