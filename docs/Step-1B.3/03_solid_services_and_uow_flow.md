# 03 — SOLID Services & Unit-of-Work Flow

Sources: `services/dispatch_service.py`, `services/optimization_service.py`.

## Claim flow (connects all Step 1B.2 pieces)
```mermaid
sequenceDiagram
    participant R as Router (1B.4, owns UoW commit)
    participant S as DispatchService
    participant P as AuthorizationPolicy
    participant D as DispatchRepository
    participant C as AsyncCacheProvider
    participant B as EventBroadcaster
    R->>S: claim_next_parcel(actor, zone, request)
    S->>P: authorize_dispatch_claim(actor, zone)
    P-->>S: ok / AuthorizationError
    S->>D: claim_next_parcel_for_zone (FOR UPDATE SKIP LOCKED)
    D-->>S: Parcel | None
    S->>D: record_dispatch_command(ASSIGN)  (flush only)
    S->>C: delete parcel:{id}
    S->>B: publish zone:{zone} PARCEL_ASSIGNED
    S-->>R: Parcel
    R->>R: COMMIT (or ROLLBACK on exception)
```

## Design decisions
- **DIP**: services import only `domain.interfaces`, `domain.models` and `schemas` DTOs — no FastAPI, no SQLAlchemy. The same service runs on Postgres/Redis or the in-memory twins.
- **UoW**: repositories `flush()`, services never `commit()`; the router/dependency commits once so claim + audit command are atomic.
- **Ordering trade-off**: cache invalidation and the broadcast happen before the commit (commit lives in the router). A subscriber could briefly see an event for a not-yet-committed row, or a rollback could leave an event emitted. 1B.4 should move invalidate/publish to an after-commit hook if strictness is required; the cache TTL bounds the damage meanwhile.
- **Cache-aside + ABAC**: cache stores `ParcelResponse` JSON; authorization always runs afterward.
- **Concurrency**: `SKIP LOCKED` makes concurrent claimers take different rows; the in-memory twin uses an `asyncio.Lock` (tested with 10 concurrent claimers over 5 parcels → 5 unique claims).

## OptimizationService and the event loop
The knapsack is O(n·W) pure-Python CPU work. Running it on the loop would freeze every WebSocket and request. `asyncio.to_thread` (default pool) or `loop.run_in_executor(executor, …)` moves it off the loop. Threads don't give CPU parallelism under the GIL, but they keep the loop responsive; pass a `ProcessPoolExecutor` for true parallelism (parcels are picklable frozen dataclasses). The test proves the work runs on a non-loop thread.
