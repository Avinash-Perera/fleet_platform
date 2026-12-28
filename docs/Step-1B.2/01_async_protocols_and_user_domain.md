# 1. Async Protocols & User Domain

## 1. `UserAccount` vs `AuthenticatedUser`

| | `UserAccount` | `AuthenticatedUser` |
|---|---|---|
| Meaning | Stored record | Verified principal on a request |
| Has `password_hash` | yes | **never** |
| Lives | Auth service ↔ `UserRepository` only | Routers, services, JWT claims, logs |

`UserAccount.to_authenticated_user()` is the single, explicit conversion and drops `password_hash` (and `email`). Because `AuthenticatedUser` has no such field, a downstream bug cannot serialize the hash: the leak is made impossible by the type, not by discipline. `UserAccount.__repr__` is also overridden to omit the hash so a stray `logger.info("%r", account)` is safe (dataclass default repr would print it).

### SSE walkthrough
- `frozen=True, slots=True`: immutable, hashable-by-value, no `__dict__`. `frozenset` zones/scopes keep it deeply immutable.
- `__post_init__` rejects blank `user_id`/`email`/`password_hash`, non-`UserRole` roles, and naive `created_at` (naive datetimes silently shift when the server TZ changes).
- Emails are normalised (`strip().lower()`) inside repositories so `Ann@X.lk` and `ann@x.lk` cannot become two accounts. Duplicates raise `DuplicateEmailError` (domain exception, no `IntegrityError` leaks).
- Interview line: *"Credentials and principals are different types, so the compiler enforces that secrets never cross the auth boundary."*

## 2. `AsyncCacheProvider` wrapping the sync `DoublyLinkedLruCache`

The frozen LRU is synchronous and thread-safe (`RLock`); Redis is async. Services should not care, so they depend on `AsyncCacheProvider` (`get/put/delete/incr`, all `async`, string values, integer TTL).
- `RedisCacheProvider`: network I/O, shared across workers.
- `InMemoryAsyncCacheAdapter`: wraps `DoublyLinkedLruCache[str, str]`. The LRU calls are O(1) and never block on I/O, so calling them directly inside `async def` is safe. An `asyncio.Lock` makes the read-modify-write in `incr` atomic with respect to other coroutines (without it, `get` → `put` has an `await`-free body but the lock documents and protects the invariant if a yield is ever added).
- `incr` keeps a **fixed window**: TTL is set only on creation (Redis: `EXPIRE ... NX`; in-memory: remembered deadline). Re-applying the TTL on every hit would turn a rate-limit window into one that never expires under steady traffic.

## 3. `EventBroadcaster` and multi-worker WebSockets

With `uvicorn --workers 4`, a dispatcher's WebSocket may be on worker A while the event is produced on worker B. In-process lists of sockets cannot bridge that. Every worker publishes to Redis; every worker subscribes and forwards to its local sockets.

`subscribe()` is deliberately a plain `def` returning an `AsyncIterator`: the in-memory version registers the queue **eagerly**, so a message published right after `subscribe()` but before the first `__anext__` is not lost. Closing the iterator (`aclose()`, `async for` exit, or task cancellation) runs the `finally` that unsubscribes.

Caveats: Redis Pub/Sub is fire-and-forget (no replay for disconnected subscribers); use Streams if durability is needed later. The in-memory queues are unbounded; real WebSocket fan-out needs a slow-consumer policy.
