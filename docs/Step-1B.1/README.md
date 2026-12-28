# Milestone 1B — Step 1B.1 (`feature/Step-1B.1`)

This folder documents everything built and verified on branch **`feature/Step-1B.1`**: backend dependencies, local Docker backing services (`pgvector` + `Redis 7`), 12-Factor `Settings`, Auth domain contracts, strict Pydantic v2 DTOs, and red-team unit tests.

---

## Documents in This Folder

| Doc | Topic | Source Files Covered |
|---|---|---|
| [01_dependencies_and_infra.md](./01_dependencies_and_infra.md) | Runtime & dev dependencies, `pytest-asyncio`, Docker Compose, `.env.example` | `pyproject.toml`, `infra/docker-compose.dev.yml`, `.env.example` |
| [02_config_and_auth_domain.md](./02_config_and_auth_domain.md) | Auth exceptions, `AuthenticatedUser`, `UserRole`, `TokenVerifier`, 12-Factor `Settings` | `src/fleetpulse/exceptions.py`, `src/fleetpulse/config.py`, `src/fleetpulse/domain/models/auth_user.py`, `src/fleetpulse/domain/interfaces/token_verifier.py` |
| [03_pydantic_schemas_and_tests.md](./03_pydantic_schemas_and_tests.md) | Strict Pydantic v2 DTOs, shared validators, and red-team test suite | `src/fleetpulse/schemas/*.py`, `tests/unit/schemas/test_schemas_and_config.py` |

---

## Clean Architecture Summary

```text
infra/docker-compose.dev.yml   # Local Postgres 16 (pgvector) + Redis 7
.env.example                   # Safe local FLEETPULSE_* defaults
src/fleetpulse/
├── config.py                  # 12-Factor Settings + @lru_cache get_settings()
├── exceptions.py              # + AuthenticationError, AuthorizationError
├── domain/
│   ├── __init__.py            # Re-exports AuthenticatedUser, UserRole, TokenVerifier
│   ├── models/
│   │   ├── __init__.py
│   │   └── auth_user.py       # UserRole(StrEnum) + AuthenticatedUser(frozen=True, slots=True)
│   └── interfaces/
│       ├── __init__.py
│       └── token_verifier.py  # @runtime_checkable TokenVerifier(Protocol)
└── schemas/
    ├── __init__.py            # Re-exports all DTOs
    ├── _common.py             # REQUEST_CONFIG, RESPONSE_CONFIG, constrained types
    ├── auth_schema.py         # LoginRequest, TokenResponse, UserPrincipalResponse
    ├── dispatch_schema.py     # CreateParcelRequest, ClaimParcelRequest, ParcelResponse, DispatchWsEvent
    ├── optimize_schema.py     # PayloadOptimizeRequest, PayloadOptimizeResponse
    └── triage_schema.py       # IncidentSeverity, IncidentTriageRequest, TriageReportResponse
tests/unit/schemas/
└── test_schemas_and_config.py # Red-team DTO, domain auth, and Settings tests
```

---

## Quality Gate Results

All static checks and tests passed after the final edit on `feature/Step-1B.1`:

```bash
uv run ruff check .          # All checks passed!
uv run ruff format --check . # 46 files already formatted
uv run mypy src tests        # Success: no issues found in 45 source files (strict)
uv run pytest -q             # 233 passed in 0.55s (217 existing + 16 schema/config tests/parametrized cases)
```

> [!NOTE]
> `infra/docker-compose.dev.yml` was written and reviewed, but containers were not started during Step 1B.1.

