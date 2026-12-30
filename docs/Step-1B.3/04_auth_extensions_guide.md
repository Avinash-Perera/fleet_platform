# 4. Future Auth Extensions Guide (No Code Changes Yet)

This guide documents **how and when** to extend FleetPulse's current auth design ([jwt_auth_service.py](../../src/fleetpulse/services/jwt_auth_service.py) + [auth_policy.py](../../src/fleetpulse/services/auth_policy.py)) when new requirements arrive.

> **Current baseline (already built):** Argon2id password hashing, dummy-hash timing-attack guard, HS256 JWTs (30-min TTL), per-token `jti` revocation via Redis, and hybrid RBAC (`UserRole` enum) + ABAC (`assigned_zones`) with `scopes` carried inside the JWT.

---

## 1. Revoke All Devices (`revoked:user:<user_id>`)

### When you need it
- A **"Log out from all devices"** button
- **Password reset / compromise recovery** (kick out stolen tokens whose `jti` you don't know)
- **Instant employee offboarding / account ban** (without waiting up to 30 minutes for existing JWTs to expire)

### How it works
Instead of storing every individual `jti` for a user, store **one timestamp** in Redis:
```text
Key:   revoked:user:<user_id>
Value: <unix_timestamp_when_revoked>
TTL:   jwt_access_token_expire_minutes * 60   (e.g. 1800s)
```
Any token issued **before** that timestamp (`claims["iat"] < revoked_at`) is rejected immediately across all devices. Tokens issued **after** the user logs back in have a newer `iat` and work normally.

### Reference snippet (add to `JwtAuthService` when needed)
```python
_REVOKED_USER_PREFIX = "revoked:user:"


async def revoke_all_user_tokens(self, user_id: str) -> None:
    ttl = self._settings.jwt_access_token_expire_minutes * 60
    if self._cache is None or ttl <= 0:
        return
    await self._cache.put(
        f"{_REVOKED_USER_PREFIX}{user_id}", str(int(self._clock().timestamp())), ttl
    )


async def is_user_revoked(self, user_id: str, iat: int) -> bool:
    if self._cache is None:
        return False
    raw = await self._cache.get(f"{_REVOKED_USER_PREFIX}{user_id}")
    return raw is not None and iat < int(raw)
```
Then inside `verify_active_token(token)`:
```python
claims = self._decode(token)
if await self.is_token_revoked(str(claims["jti"])):
    raise AuthenticationError(_INVALID_TOKEN)
if await self.is_user_revoked(str(claims["sub"]), int(claims["iat"])):
    raise AuthenticationError(_INVALID_TOKEN)
```

### Edge case & trade-off
- **Same-second login race:** If a user logs out and logs back in within the **exact same Unix second**, `iat == revoked_at`. Using `<` (not `<=`) keeps the brand-new token valid. Or compare millisecond timestamps if sub-second precision matters.
- **Cost:** One extra `GET` in Redis per protected request (sub-millisecond). Or fetch both keys in one `MGET` round trip.
- **Availability trade-off:** If Redis goes down, choose **fail-closed** (reject requests — safer for banking/admin) or **fail-open** (accept valid JWTs until Redis returns — higher availability for low-risk reads).

---

## 2. Extending to Separate `roles`, `permissions` & `role_permissions` Tables

### Current design vs. DB-driven RBAC

Right now:
- Roles are a Python enum: `UserRole` (`ADMIN`, `DISPATCHER`, `DRIVER`, `ANALYST`, `PIPELINE_SERVICE`).
- Fine-grained permissions are stored on `users.scopes` (`JSON` list) and carried in the JWT.
- Zone scoping (ABAC) is stored on `users.assigned_zones` (`JSON` list) and enforced by `AuthorizationPolicy`.

When you outgrow that, normalize into 4 tables:

```mermaid
erDiagram
    USERS ||--o{ USER_ROLES : "has"
    ROLES ||--o{ USER_ROLES : "assigned to"
    ROLES ||--o{ ROLE_PERMISSIONS : "grants"
    PERMISSIONS ||--o{ ROLE_PERMISSIONS : "included in"

    ROLES {
        string role_id PK
        string name UK
        string description
    }
    PERMISSIONS {
        string permission_id PK
        string code UK "e.g. dispatch:claim"
        string description
    }
    ROLE_PERMISSIONS {
        string role_id PK,FK
        string permission_id PK,FK
    }
    USER_ROLES {
        string user_id PK,FK
        string role_id PK,FK
    }
```

### When to migrate to DB-driven tables
Move to separate tables **only** when you hit one of these real triggers:
1. **Customer-defined custom roles** (multi-tenant SaaS where Org A creates `"Regional Supervisor"` without a code deploy).
2. **Bulk permission changes** (rename or revoke `"dispatch:claim"` across 10,000 users in one SQL `DELETE` instead of updating every `users.scopes` JSON blob).
3. **Compliance / audit admin UI** (auditors ask for a live table/screen showing who granted which permission to which role and when).
4. **Users holding multiple roles simultaneously** (e.g. a user who is both `DISPATCHER` and `ANALYST`).

### Trade-offs

| Dimension | Enum + `users.scopes` JSON (**Current**) | Separate `roles` / `permissions` DB tables |
|---|---|---|
| **Simplicity** | Very simple; zero extra tables or JOINs | Higher complexity (4 tables, migrations, seed scripts, admin UI) |
| **Performance** | Zero DB lookup per request (all in JWT) | Requires JOINs on login + caching (e.g. Redis) if checked live |
| **Type safety** | Compile-time (`mypy` catches invalid `UserRole`) | Runtime strings (typos fail only in tests/prod) |
| **Dynamic changes** | Needs code deploy for new roles | Instant at runtime via DB/UI |
| **Revoking a permission across all users** | Must update every user row + revoke tokens | Single row delete in `role_permissions` (+ cache invalidation) |
| **ABAC (`assigned_zones`)** | Still enforced in `AuthorizationPolicy` | **Still enforced in `AuthorizationPolicy`** |

### Recommended migration path (zero big-bang rewrite)
1. Add the 4 tables via a new Alembic migration (`roles`, `permissions`, `role_permissions`, `user_roles`) and seed the 5 existing `UserRole` values.
2. Load a user's resolved permission codes at login and keep putting them in the JWT `"scopes"` claim — **nothing in the routers changes**.
3. Add a `require_scope(user, "dispatch:claim")` helper to `AuthorizationPolicy` and gradually replace `require_roles(...)` calls with `require_scope(...)`.
4. Keep `require_zone_access(user, zone_id)` exactly as it is — DB roles never replace ABAC zone checks.

---

## 3. Refresh Tokens (with Rotation & Reuse Detection)

### Why you need it
Access JWTs should stay short (15 min) so a stolen token dies quickly. A **refresh token** lets the user stay logged in for 7–30 days without re-entering their password — and because it is stored server-side (**hashed**), it can be revoked immediately.

### Schema (new Alembic migration)
```python
class RefreshTokenModel(Base):
    __tablename__ = "refresh_tokens"

    token_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"), index=True)
    family_id: Mapped[str] = mapped_column(String(64), index=True)  # groups one login session
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # SHA-256 hex
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    replaced_by_id: Mapped[str | None] = mapped_column(String(64), default=None)
```

### Reference flow (issue + rotate + reuse detection)
```python
import hashlib
import secrets
import uuid
from datetime import timedelta


def _hash_opaque_token(raw_token: str) -> str:
    # SHA-256 is correct here (high-entropy random token, NOT a human password).
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def issue_refresh_token(
    session: AsyncSession,
    user_id: str,
    now: datetime,
    family_id: str | None = None,
    ttl_days: int = 14,
) -> tuple[str, RefreshTokenModel]:
    raw = secrets.token_urlsafe(48)
    row = RefreshTokenModel(
        token_id=uuid.uuid4().hex,
        user_id=user_id,
        family_id=family_id or uuid.uuid4().hex,
        token_hash=_hash_opaque_token(raw),
        expires_at=now + timedelta(days=ttl_days),
    )
    session.add(row)
    await session.flush()
    return raw, row


async def rotate_refresh_token(
    session: AsyncSession,
    raw_token: str,
    now: datetime,
) -> tuple[str, str]:
    """Return `(user_id, new_raw_refresh_token)`. Revokes whole family on reuse."""
    token_hash = _hash_opaque_token(raw_token)
    stmt = (
        select(RefreshTokenModel)
        .where(RefreshTokenModel.token_hash == token_hash)
        .with_for_update()  # serialize concurrent refreshes
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None or row.expires_at <= now:
        raise AuthenticationError("Invalid or expired refresh token.")

    if row.revoked_at is not None:
        # Reuse detected! Someone replayed an already-rotated token -> revoke whole family.
        await session.execute(
            update(RefreshTokenModel)
            .where(RefreshTokenModel.family_id == row.family_id)
            .values(revoked_at=now)
        )
        raise AuthenticationError("Invalid or expired refresh token.")

    new_raw, new_row = await issue_refresh_token(session, row.user_id, now, family_id=row.family_id)
    row.revoked_at = now
    row.replaced_by_id = new_row.token_id
    await session.flush()
    return row.user_id, new_raw
```

### Key security notes
- **Store in an `HttpOnly; Secure; SameSite=Lax` cookie** (never `localStorage`, which JavaScript XSS can read).
- **Use SHA-256, not Argon2id**, for high-entropy random tokens (`secrets.token_urlsafe(48)` has 384 bits of entropy — brute force is impossible, and SHA-256 is fast for DB lookups).
- **Lock the row (`with_for_update()`)** so two parallel tabs refreshing at the same millisecond don't falsely trigger reuse detection.

---

## 4. Forgot Password (Single-Use Reset Token)

### Security rules
1. **Always return `200 OK`** with the same message (`"If the account exists, a reset email was sent."`) — prevents attackers from discovering registered emails.
2. **Store only the SHA-256 hash** of the reset token with a **15–30 min TTL** and mark it **single-use** (`used_at`).
3. On successful reset: update `password_hash` with **Argon2id**, mark the reset token used, **revoke all refresh tokens** for that user, and call **`revoke_all_user_tokens(user_id)`** in Redis.

### Schema
```python
class PasswordResetTokenModel(Base):
    __tablename__ = "password_reset_tokens"

    token_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
```

### Reference flow
```python
async def request_password_reset(
    session: AsyncSession,
    email: str,
    user_repo: UserRepository,
    email_sender: EmailSender,  # Protocol wrapping SES / SMTP / Resend
    now: datetime,
) -> None:
    account = await user_repo.get_by_email(email)
    if account is None or not account.is_active:
        return  # silent: caller still returns HTTP 200 OK

    raw = secrets.token_urlsafe(32)
    session.add(
        PasswordResetTokenModel(
            token_id=uuid.uuid4().hex,
            user_id=account.user_id,
            token_hash=_hash_opaque_token(raw),
            expires_at=now + timedelta(minutes=20),
        )
    )
    await session.flush()
    await email_sender.send_reset_link(account.email, raw)  # never log `raw`!


async def confirm_password_reset(
    session: AsyncSession,
    raw_token: str,
    new_plain_password: str,
    auth: JwtAuthService,
    now: datetime,
) -> None:
    token_hash = _hash_opaque_token(raw_token)
    stmt = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.token_hash == token_hash)
        .with_for_update()
    )
    reset_row = (await session.execute(stmt)).scalar_one_or_none()
    if reset_row is None or reset_row.used_at is not None or reset_row.expires_at <= now:
        raise AuthenticationError("Invalid or expired reset token.")

    # Mark single-use token consumed BEFORE updating credentials.
    reset_row.used_at = now
    # Invalidate any other outstanding reset links for this user too.
    await session.execute(
        update(PasswordResetTokenModel)
        .where(
            PasswordResetTokenModel.user_id == reset_row.user_id,
            PasswordResetTokenModel.used_at.is_(None),
        )
        .values(used_at=now)
    )
    # Update password + revoke all existing sessions.
    await session.execute(
        update(UserModel)
        .where(UserModel.user_id == reset_row.user_id)
        .values(password_hash=auth.hash_password(new_plain_password))
    )
    await session.execute(
        update(RefreshTokenModel)
        .where(RefreshTokenModel.user_id == reset_row.user_id)
        .values(revoked_at=now)
    )
    await session.flush()
    await auth.revoke_all_user_tokens(reset_row.user_id)
```

---

## 5. MFA / 2FA (TOTP Authenticator App + Recovery Codes)

### Extra dependency when you implement it
```bash
uv add pyotp cryptography
```
- `pyotp`: generates & verifies 6-digit RFC 6238 TOTP codes (Google Authenticator / Authy / 1Password).
- `cryptography` (`Fernet` / AES-GCM): encrypts `totp_secret` at rest in Postgres (unlike passwords, the server must read the secret back to verify TOTP codes).

### Schema additions
```python
# On UserModel:
mfa_enabled: Mapped[bool] = mapped_column(default=False)
totp_secret_encrypted: Mapped[str | None] = mapped_column(String(255), default=None)


# Separate table for single-use backup codes (stored hashed with Argon2id or SHA-256):
class MfaRecoveryCodeModel(Base):
    __tablename__ = "mfa_recovery_codes"

    code_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.user_id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(255))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
```

### Two-step login flow
1. **`POST /auth/login`** verifies email + Argon2id password:
   - If `not account.mfa_enabled`: return full access + refresh tokens as usual.
   - If `account.mfa_enabled`: return a **5-minute pending token** (with `"stage": "mfa_pending"`, **never** accepted by normal protected endpoints!).
2. **`POST /auth/mfa/verify`** takes `{pending_token, code}`:
   - Rate-limit strictly (e.g. **5 attempts per 5 min per `user_id`** via `AsyncCacheProvider.incr`) — a 6-digit code only has 1,000,000 possibilities.
   - Decrypt `totp_secret_encrypted` and verify with `pyotp.TOTP(secret).verify(code, valid_window=1)` (allows ±30 s clock drift).
   - Guard against **code replay** by caching `mfa:used:<user_id>:<code>` in Redis for 90 s (reject if already used).
   - On success: issue the real access JWT + refresh token.

### Reference helper
```python
import pyotp


def verify_totp_code(secret: str, code: str) -> bool:
    if len(code) != 6 or not code.isdigit():
        return False
    return pyotp.TOTP(secret).verify(code, valid_window=1)


async def consume_mfa_code(
    cache: AsyncCacheProvider,
    user_id: str,
    secret: str,
    code: str,
) -> bool:
    # 1. Brute-force limit: max 5 attempts per 5 minutes per user.
    attempts = await cache.incr(f"mfa:attempts:{user_id}", ttl_seconds=300)
    if attempts > 5:
        raise RateLimitExceededError("Too many MFA attempts.")

    # 2. Check the 6-digit TOTP code.
    if not verify_totp_code(secret, code):
        return False

    # 3. Replay guard: reject the same code if submitted twice within its 90s validity window.
    replay_key = f"mfa:used:{user_id}:{code}"
    if await cache.get(replay_key) is not None:
        return False
    await cache.put(replay_key, "1", ttl_seconds=90)
    await cache.delete(f"mfa:attempts:{user_id}")
    return True
```

### Important production note
Always generate ~10 one-time **recovery codes** (e.g. `secrets.token_hex(4)` formatted `XXXX-XXXX`) when a user enables MFA, show them once, and store only their hashes in `mfa_recovery_codes`. Also add a separate `"stage": "access"` check in `JwtAuthService._decode()` so an `"mfa_pending"` token can **never** be used as a full access token.

