# 03 — Live 50-Client `SKIP LOCKED` & `EXPLAIN ANALYZE` Proofs

Sources: `tests/integration/conftest.py`, `tests/integration/test_postgres_skip_locked.py`, `tests/integration/test_redis_pubsub_fanout.py`.

## 1. 50-Client Concurrent `SKIP LOCKED` Proof
The test seeds `5` `PENDING` parcels in `CMB-01` and launches **50 concurrent coroutines** (each with its own SQLAlchemy `AsyncSession` / Postgres transaction) executing `claim_next_parcel_for_zone("CMB-01", "DRV-1")`:

```sql
SELECT ... FROM parcels
WHERE zone_id = 'CMB-01' AND status = 'PENDING'
ORDER BY priority DESC, sla_deadline ASC, parcel_id ASC
LIMIT 1
FOR UPDATE SKIP LOCKED;
```

Invariants asserted:
- Exactly **5 distinct** `parcel_id`s are claimed (zero double-dispatch).
- Exactly **45** callers receive `None` (mapped to HTTP `204 No Content`).
- Exactly **5** `ASSIGN` audit rows exist in `dispatch_commands`.

Because `SKIP LOCKED` skips rows locked by another open transaction instead of blocking behind them, each worker grabs the next highest-priority unlocked row immediately — zero deadlocks and zero lost updates.

## 2. Keyset `EXPLAIN (ANALYZE, FORMAT JSON)` Proof
The test seeds `2,000` `PENDING` parcels, runs `ANALYZE parcels` so the planner has real statistics, and executes:
```sql
EXPLAIN (ANALYZE, FORMAT JSON)
SELECT ... FROM parcels
WHERE zone_id = 'CMB-01' AND status = 'PENDING'
ORDER BY priority DESC, sla_deadline ASC, parcel_id ASC
LIMIT 51;
```

Invariants asserted:
- `ix_parcels_pending_queue` appears in the plan's `Index Name` set.
- **No `Sort` node** appears anywhere in the plan tree, proving the partial sorted index satisfies both the filter and mixed `DESC`/`ASC` order directly in index order.

## 3. Concurrent Keyset Walk
A reader pages through 40 parcels (`limit=5`) while another task concurrently claims 10 head parcels. The test asserts zero duplicate `parcel_id`s across the entire walk (impossible with naive `OFFSET` pagination).

## 4. Two-Worker Redis Pub/Sub & Atomic `GETDEL` Proof
- Creates **two independent `Redis` clients / `RedisEventBroadcaster` instances** simulating two Uvicorn worker processes: Worker A publishes `PARCEL_ASSIGNED`, Worker B's subscriber receives it live.
- Fires 25 concurrent `cache.pop(ticket_key)` (`GETDEL`) calls against a single WS ticket and asserts exactly **1 winner** and **24 `None`s**.

