# 3. `SKIP LOCKED` & Redis Adapters

## 1. Claiming work with `FOR UPDATE SKIP LOCKED`

```sql
SELECT ... FROM parcels
WHERE zone_id = :z AND status = 'PENDING'
ORDER BY priority DESC, sla_deadline ASC
LIMIT 1
FOR UPDATE SKIP LOCKED;
```
Then, in the same transaction, `status='ASSIGNED'`, `assigned_driver_id=:d`, `flush()`.

Without locking, two dispatchers both read the same top parcel and both "win" (lost update). With plain `FOR UPDATE`, the second one **blocks** behind the first, serialising all dispatchers. With `SKIP LOCKED`, the second transaction skips rows locked by others and takes the next best parcel: no double assignment, no waiting. Postgres docs note this gives an intentionally "inconsistent" view, ideal for queue-like tables and wrong for general reporting.

Under the hood: the row lock is a tuple-header xmax mark held until commit/rollback. **The caller must commit** (or roll back) promptly; a long-lived transaction holds the lock and starves the zone. If the transaction rolls back, the parcel is visible again automatically.

Race it protects: the status re-check is part of the locked row read, so a parcel assigned by a concurrent committed transaction no longer matches `status='PENDING'`.

## 2. The composite index

`ix_parcels_dispatch_queue (zone_id, status, priority, sla_deadline)`: equality columns first (`zone_id`, `status`), then the sort columns. Postgres walks the index range for `(zone, 'PENDING')`, reads entries in `priority, sla_deadline` order, and stops at `LIMIT 1`: no table scan, no sort. Caveat: the query sorts `priority DESC, sla_deadline ASC`; a mixed-direction order cannot be read straight from an all-ASC btree, so Postgres may sort the pending subset. If `EXPLAIN` shows that sort on a hot path, make the index `(zone_id, status, priority DESC, sla_deadline ASC)` in a new migration. Check with `EXPLAIN (ANALYZE)` on realistic data.

Tests compile the statement for the PostgreSQL dialect and assert the literal `FOR UPDATE SKIP LOCKED` and `ORDER BY parcels.priority DESC, parcels.sla_deadline ASC` (offline). True concurrency behaviour needs a live Postgres, which is out of scope for Step 1B.2; `InMemoryDispatchRepository` uses an `asyncio.Lock` to mirror the "no double assign" contract and is tested with 25 concurrent claimers over 10 parcels.

## 3. Redis `INCR` + `EXPIRE`

```python
async with redis.pipeline(transaction=True) as pipe:  # MULTI ... EXEC
    pipe.incr(key)
    pipe.expire(key, ttl, nx=True)
    results = await pipe.execute()
```
- Two separate commands are not atomic: a crash between `INCR` and `EXPIRE` leaves a counter that never expires (a permanently rate-limited client). `MULTI/EXEC` runs both without interleaving.
- `NX` sets the TTL only if none exists, giving a fixed window instead of a sliding-forever one. `EXPIRE ... NX` needs Redis ≥ 7.0 (our compose file uses Redis 7).
- Clients must use `decode_responses=True` so values are `str`.
- Used for rate and LLM-cost counters.

## 4. Redis Pub/Sub teardown

```python
pubsub = redis.pubsub()
try:
    await pubsub.subscribe(channel)
    async for message in pubsub.listen():
        if message["type"] == "message":
            yield message["data"]
finally:
    await pubsub.unsubscribe(channel)
    await pubsub.aclose()
```
A `PubSub` holds a dedicated connection. If the WebSocket disconnects and we skip cleanup, that connection and server-side subscription leak (one per dropped client, until Redis hits `maxclients`). `listen()` also yields `subscribe` confirmation messages, so we filter on `type == "message"`. The `finally` runs on `aclose()` and on task cancellation.

## SSE talking points
- `SKIP LOCKED` vs advisory locks vs optimistic versioning: queue semantics with zero waiting.
- Why flush, not commit, inside the repository: the service owns the unit of work, so claim + command record commit atomically.
- Pub/Sub is at-most-once; Streams or an outbox if delivery guarantees are required.
