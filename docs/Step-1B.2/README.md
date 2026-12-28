# Milestone 1B — Step 1B.2: Async Data Access Layer

Everything built in Step 1B.2: pure-Python async Protocols and read models, SQLAlchemy 2.0 async ORM with real ForeignKeys, JOIN/eager-loading queries, PostgreSQL `FOR UPDATE SKIP LOCKED` dispatch, async Alembic, Redis cache and Pub/Sub adapters, in-memory twins for offline tests, and red-team tests.

## Documents

| Doc | Topic | Source Files |
|---|---|---|
| [01_async_protocols_and_user_domain.md](./01_async_protocols_and_user_domain.md) | `UserAccount` vs `AuthenticatedUser`, `AsyncCacheProvider`, `EventBroadcaster` | `domain/models/user_account.py`, `domain/interfaces/*.py` |
| [02_sqlalchemy_orm_joins_and_alembic.md](./02_sqlalchemy_orm_joins_and_alembic.md) | 5-table ERD, `joinedload` vs `selectinload` vs N+1, `MissingGreenlet`, async Alembic | `repositories/orm_models.py`, `database.py`, `_mappers.py`, `migrations/` |
| [03_skip_locked_and_redis_adapters.md](./03_skip_locked_and_redis_adapters.md) | `SKIP LOCKED`, composite index, Redis `INCR`+`EXPIRE`, Pub/Sub teardown | `postgres_dispatch_repo.py`, `redis_*.py` |

## Clean Architecture Tree

```text
alembic.ini
migrations/
├── env.py                       # async run_async_migrations (settings.database_url, Base.metadata)
├── script.py.mako
└── versions/0001_initial_schema.py
src/fleetpulse/
├── exceptions.py                # + DuplicateEmailError
├── domain/                      # 100% pure Python (no SQLAlchemy / Redis imports)
│   ├── models/
│   │   ├── user_account.py      # UserAccount (+ to_authenticated_user)
│   │   ├── parcel_details.py    # ParcelDetails   (JOIN read model)
│   │   ├── zone_pending_summary.py  # ZonePendingSummary (JOIN read model)
│   │   └── dispatch_views.py    # convenience re-export of the two read models
│   └── interfaces/
│       ├── user_repository.py
│       ├── async_cache_provider.py
│       ├── event_broadcaster.py
│       └── dispatch_repository.py   # + create_parcel, get_parcel_with_details, list_zones_with_pending_parcels
└── repositories/
    ├── database.py              # engine + session factory
    ├── orm_models.py            # Base + 5 tables
    ├── _mappers.py              # ORM -> frozen dataclass (the only ORM exit)
    ├── postgres_dispatch_repo.py / in_memory_dispatch_repo.py
    ├── postgres_user_repo.py     / in_memory_user_repo.py
    ├── redis_cache_provider.py   # RedisCacheProvider + InMemoryAsyncCacheAdapter
    └── redis_event_broadcaster.py # RedisEventBroadcaster + InMemoryEventBroadcaster
tests/unit/repositories/
├── test_orm_and_sql_queries.py
└── test_adapters.py
```

`dsa_core/` is untouched (`git status src/fleetpulse/dsa_core` is clean).

## Design notes / deviations to know

- `UserAccount` field order puts `created_at` before the defaulted fields (a dataclass cannot have a non-default field after defaults); all call sites use keywords or the documented order.
- 1-class-per-file: the spec's `dispatch_views.py` holds two models, so each lives in its own file (`parcel_details.py`, `zone_pending_summary.py`) and `dispatch_views.py` re-exports both.
- The spec places two classes in `redis_cache_provider.py` and `redis_event_broadcaster.py` (Redis + in-memory twin); kept as specified.
- `Parcel` has no `status`; status lives on the ORM row and is exposed via `ParcelDetails.status`.
- Repositories take an `AsyncSession`; the caller (service / unit of work) owns commit and rollback. They only `flush()`.
- Migrations are not executed against a live Postgres in this step (no Docker required); `alembic upgrade head --sql` was verified offline.

## Quality Gate

```text
$ uv run ruff check . && uv run ruff format --check . && uv run mypy src tests && uv run pytest -v
All checks passed!
70 files already formatted
Success: no issues found in 63 source files
============================= 275 passed in 1.34s ==============================
```
