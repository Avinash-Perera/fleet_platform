# 1. Dependencies & Local Backing Services

Covers changes in [`pyproject.toml`](../../pyproject.toml), [`infra/docker-compose.dev.yml`](../../infra/docker-compose.dev.yml), and [`.env.example`](../../.env.example).

---

## Dependencies (`pyproject.toml` via `uv`)

### Runtime Packages
| Package | Version Constraint | Role in FleetPulse |
|---|---|---|
| `fastapi` | latest | Async HTTP & WebSocket API framework |
| `pydantic` | `>=2.10` | Strict v2 DTO validation (Rust `pydantic-core`) |
| `pydantic-settings` | latest | 12-Factor typed env loading (`FLEETPULSE_*`) |
| `sqlalchemy[asyncio]` | `>=2.0` | Async ORM & Core SQL expression layer |
| `asyncpg` | latest | High-performance async PostgreSQL wire driver |
| `alembic` | latest | Schema migrations |
| `redis` | `>=5.2` | Async Redis client (cache, rate limiting, Pub/Sub) |
| `uvicorn[standard]` | latest | ASGI server (`uvloop` + `httptools` + `websockets`) |
| `httpx` | latest | Async HTTP client & FastAPI `AsyncClient` testing |
| `pyjwt` | latest | JWT signing & verification |
| `pwdlib[argon2]` | latest | Modern Argon2id password hashing |

### Dev Dependencies & Pytest Async Config
Added `pytest-asyncio` under `[dependency-groups].dev` and configured `[tool.pytest.ini_options]`:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
addopts = ["-ra", "--strict-markers"]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

- **`asyncio_mode = "auto"`**: Automatically runs `async def test_*` functions without needing `@pytest.mark.asyncio` on every test.
- **`asyncio_default_fixture_loop_scope = "function"`**: Isolates each test's event loop and eliminates the `pytest-asyncio` deprecation warning about unset fixture loop scope.

---

## Local Dev Backing Services (`infra/docker-compose.dev.yml`)

```yaml
name: fleetpulse-dev

services:
  postgres:
    image: pgvector/pgvector:pg16
    container_name: fleetpulse-postgres
    environment:
      POSTGRES_USER: fleetpulse
      POSTGRES_PASSWORD: fleetpulse
      POSTGRES_DB: fleetpulse
    ports:
      - "5432:5432"
    volumes:
      - fleetpulse_pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U fleetpulse -d fleetpulse"]
      interval: 5s
      timeout: 3s
      retries: 10

  redis:
    image: redis:7-alpine
    container_name: fleetpulse-redis
    ports:
      - "6379:6379"
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 10

volumes:
  fleetpulse_pgdata:
```

### Usage
```bash
docker compose -f infra/docker-compose.dev.yml up -d
docker compose -f infra/docker-compose.dev.yml ps
```

---

## Environment Template (`.env.example`)

`.env.example` provides local-only defaults matching `Settings` in `src/fleetpulse/config.py` (`.gitignore` ignores `.env` and `.env.*` while keeping `!.env.example` tracked):

```dotenv
# Local development defaults only. NEVER reuse these values in production.
FLEETPULSE_ENVIRONMENT=local
FLEETPULSE_DATABASE_URL=postgresql+asyncpg://fleetpulse:fleetpulse@localhost:5432/fleetpulse
FLEETPULSE_REDIS_URL=redis://localhost:6379/0
FLEETPULSE_JWT_SECRET_KEY=dev-only-insecure-secret-change-me-32-bytes-min
FLEETPULSE_JWT_ALGORITHM=HS256
FLEETPULSE_JWT_ACCESS_TOKEN_EXPIRE_MINUTES=30
FLEETPULSE_RATE_LIMIT_REQUESTS=100
FLEETPULSE_RATE_LIMIT_WINDOW_SECONDS=60
```

