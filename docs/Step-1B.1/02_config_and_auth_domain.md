# 2. Configuration & Auth Domain Contracts

Covers [`exceptions.py`](../../src/fleetpulse/exceptions.py), [`auth_user.py`](../../src/fleetpulse/domain/models/auth_user.py), [`token_verifier.py`](../../src/fleetpulse/domain/interfaces/token_verifier.py), [`config.py`](../../src/fleetpulse/config.py), and package re-exports in `domain/`.

---

## 1. Auth Exceptions (`src/fleetpulse/exceptions.py`)

Added two domain exceptions inheriting from `FleetPulseError`:
- **`AuthenticationError`**: Raised when credentials or an access token are missing, invalid, or expired (maps to HTTP `401 Unauthorized` in the router layer).
- **`AuthorizationError`**: Raised when an authenticated principal lacks role, zone, or scope permissions for an action (maps to HTTP `403 Forbidden`).

Keeping these in `exceptions.py` ensures `domain/` and `services/` never import `fastapi.HTTPException`.

---

## 2. `UserRole` & `AuthenticatedUser` (`src/fleetpulse/domain/models/auth_user.py`)

```python
class UserRole(StrEnum):
    ADMIN = "admin"
    DISPATCHER = "dispatcher"
    DRIVER = "driver"
    ANALYST = "analyst"
    PIPELINE_SERVICE = "pipeline_service"


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    user_id: str
    role: UserRole
    assigned_zones: frozenset[str] = frozenset()
    scopes: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        require_non_empty(self.user_id, "user_id")
        if not isinstance(self.role, UserRole):
            raise ValueError("role must be a UserRole member.")
        for zone in self.assigned_zones:
            require_non_empty(zone, "assigned_zones entry")
        for scope in self.scopes:
            require_non_empty(scope, "scopes entry")
```

### SSE Walkthrough & Edge-Case Guards
- **CPython memory & immutability**: `slots=True` eliminates per-instance `__dict__` (~104+ bytes saved per object on 64-bit CPython), storing attributes in fixed-offset C struct slots. `frozen=True` blocks attribute mutation (`FrozenInstanceError`) and auto-generates `__hash__`.
- **Why `frozenset[str]` instead of `set[str]` or `list[str]`**: A `frozen=True` dataclass containing a mutable `set` or `list` is unhashable (`TypeError: unhashable type`) and can still be mutated in place. `frozenset` guarantees full deep immutability, `O(1)` membership checks (`zone in user.assigned_zones`), and safe use as dict keys or cache keys.
- **Why `UserRole(StrEnum)`**: Serializes cleanly to lowercase strings in JSON/JWT claims while preserving `isinstance(role, UserRole)` type safety.
- **What breaks without `__post_init__`**: A whitespace `user_id="   "`, a blank zone `" "`, or a raw string role `"admin"` would silently propagate into RBAC checks and audit logs.

---

## 3. `TokenVerifier` Protocol (`src/fleetpulse/domain/interfaces/token_verifier.py`)

```python
@runtime_checkable
class TokenVerifier(Protocol):
    """Access-token verification contract (JWT today, any IdP tomorrow)."""

    def verify_access_token(self, token: str) -> AuthenticatedUser:
        """Return the principal for `token`, or raise `AuthenticationError`."""
        ...
```

- **Dependency Inversion (SOLID DIP)**: Application services and FastAPI dependencies depend on `TokenVerifier`, not `pyjwt`. Swapping local HS256 JWTs for Auth0/Cognito/OIDC requires only a new adapter implementing `verify_access_token`.
- **`@runtime_checkable`**: Enables `isinstance(obj, TokenVerifier)` in tests and DI container wiring checks.

All three (`UserRole`, `AuthenticatedUser`, `TokenVerifier`) are re-exported in:
- `src/fleetpulse/domain/models/__init__.py`
- `src/fleetpulse/domain/interfaces/__init__.py`
- `src/fleetpulse/domain/__init__.py`

---

## 4. 12-Factor `Settings` (`src/fleetpulse/config.py`)

```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FLEETPULSE_", env_file=".env", extra="ignore")

    environment: str = "local"
    database_url: str = "postgresql+asyncpg://fleetpulse:fleetpulse@localhost:5432/fleetpulse"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str = Field(
        default="dev-only-insecure-secret-change-me-32-bytes-min", min_length=16
    )
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, gt=0)
    rate_limit_requests: int = Field(default=100, gt=0)
    rate_limit_window_seconds: int = Field(default=60, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

### SSE Walkthrough & Edge-Case Guards
- **`env_prefix="FLEETPULSE_"`**: Prevents collisions with system/container env vars like `ENVIRONMENT` or `DATABASE_URL` from unrelated tools.
- **`extra="ignore"`**: Unlike request DTOs (which use `extra="forbid"`), `Settings` ignores unrelated shell/OS variables or future env keys during rolling deployments.
- **Fail-fast constraints**: `min_length=16` on `jwt_secret_key` and `gt=0` on numeric limits prevent deploying with empty secrets or zero/negative rate limits.
- **`@lru_cache` on `get_settings()`**: Avoids re-reading `.env` from disk on every FastAPI request (`Depends(get_settings)`), while tests can call `get_settings.cache_clear()` or override the dependency cleanly.

