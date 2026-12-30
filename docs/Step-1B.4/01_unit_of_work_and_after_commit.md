# 01 — Unit of Work & After-Commit Side Effects

Sources: `services/post_commit.py`, `services/dispatch_service.py`, `routers/dependencies.py`.

## Request Lifecycle

```mermaid
sequenceDiagram
    participant C as HTTP Client
    participant R as FastAPI Router
    participant U as get_uow (UoW)
    participant S as DispatchService
    participant DB as PostgreSQL (AsyncSession)
    participant PC as PostCommitActions
    participant RD as Redis Cache / PubSub

    C->>R: POST /api/v1/zones/CMB-01/claim
    R->>U: enter request scope
    U->>DB: open AsyncSession + create PostCommitActions
    R->>S: claim_next_parcel(actor, zone, req, uow.post_commit)
    S->>DB: SELECT ... FOR UPDATE SKIP LOCKED + flush()
    S->>DB: INSERT dispatch_commands + flush()
    S->>PC: add(cache.delete parcel:{id})
    S->>PC: add(broadcaster.publish PARCEL_ASSIGNED)
    S-->>R: ParcelRecord
    R-->>U: return response body
    alt No exception raised
        U->>DB: COMMIT
        DB-->>U: committed durably
        U->>PC: await post_commit.run(logger)
        PC->>RD: DELETE parcel:{id}
        PC->>RD: PUBLISH zone:CMB-01 (event_id, schema_version=1)
        Note over PC,RD: Any exception here is logged<br/>and NEVER turns the 200 into a 500.
        U-->>C: 200 OK (ParcelResponse)
    else Exception raised (e.g. ConflictError / IntegrityError)
        U->>DB: ROLLBACK
        Note over U,PC: PostCommitActions is discarded;<br/>zero cache writes or WS events emitted.
        U-->>C: 4xx/5xx application/problem+json
    end
```

## Why Events Wait for Commit
If cache writes or Pub/Sub broadcasts happen inside `DispatchService` before `session.commit()`:
1. **Phantom events:** A rolled-back transaction still notifies every WebSocket client about a parcel creation or driver claim that never happened.
2. **Read-before-visible race:** Subscribers reacting to `PARCEL_CREATED` immediately query `GET /api/v1/parcels/{id}` from Postgres and hit `404` because the creating transaction hasn't committed yet.
3. **Poisoned cache:** Caching an uncommitted row leaves stale data in Redis even after a `ROLLBACK`.

Deferring both cache mutation and `DispatchWsEvent` publication to `PostCommitActions` guarantees:
- Rolled-back requests emit **zero** side effects.
- External consumers only observe state that is already durable in Postgres.

## Why After-Commit Failures Do Not Fail the Request
Once `await session.commit()` returns successfully, the database change is **permanent**. Returning HTTP `500` because Redis blipped afterward lies to the client and triggers duplicate retries on non-idempotent operations. `PostCommitActions.run()` catches and logs every exception with full traceback so the caller receives `200`/`201` matching committed reality.

## Future Upgrade: Transactional Outbox
`PostCommitActions` eliminates pre-commit phantom events, but still leaves a small crash window between `COMMIT` and `PUBLISH` if the worker process is killed immediately after commit. For at-least-once delivery across crashes, the upgrade path is the **Transactional Outbox** pattern:
1. Write the `DispatchWsEvent` JSON row to an `outbox_events` table in the **same DB transaction** as the parcel update.
2. A background relay polls unpublished rows (`SELECT ... FOR UPDATE SKIP LOCKED`), publishes to Redis/Kafka, and marks `published_at`.
3. Consumers deduplicate using `event_id` (already added to `DispatchWsEvent` alongside `schema_version = 1`).

