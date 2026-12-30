# 01 — WebSocket Backpressure & Connection Lifecycle

Source: `src/fleetpulse/routers/ws_router.py`, `src/fleetpulse/routers/auth_router.py`.

## Failure Modes Defended

| Failure Mode | Defense | Close Code |
|---|---|---|
| Cross-Site WebSocket Hijacking (CSWSH) | Pre-accept `Origin` allow-list check against `settings.cors_allow_origins` (missing `Origin` rejected outside `local` when configured) | `4403` |
| Replay / stolen ticket / revoked JWT | Atomic `cache.pop()` (`GETDEL`), `exp` check, `jti_hash` denylist, `user_revoked_after` check, DB `is_active` check | `4401` |
| Cross-zone snooping | RBAC/ABAC `authorize_ws_subscribe(principal, zone_id)` before `accept()` | `4403` |
| Single user opening thousands of sockets | `app.state.ws_active_connections` cap enforced via `ws_max_connections_per_user`, always decremented in `finally:` | `4429` |
| Slow consumer causing unbounded RAM growth | Bounded `asyncio.Queue(maxsize=ws_max_queue_size)` between broadcaster stream and socket sender | `4408` |
| Expired/revoked user staying connected forever | Periodic heartbeat tick (`ws_heartbeat_seconds`) re-checks `exp`, `jti_hash`, and `user_revoked_after` | `4401` |

## 4-Task Architecture

```mermaid
flowchart LR
    Sub["EventBroadcaster stream"] --> Pump["_pump_stream (put_nowait)"]
    HB["_heartbeat (re-verify JWT + put_nowait)"] --> Q["Bounded asyncio.Queue (maxsize=64)"]
    Pump --> Q
    Q --> Sender["_sender (websocket.send_text)"]
    WS["Client WebSocket"] --> Watch["_watch_disconnect"]
```

When `put_nowait` raises `asyncio.QueueFull`, `_pump_stream` or `_heartbeat` raises `_SlowConsumerError`. `asyncio.wait(..., FIRST_COMPLETED)` immediately cancels the sibling tasks, unsubscribes via `async with aclosing(stream):`, closes the socket with `4408`, and frees the user's connection slot in `finally:`.

## Mid-Stream Heartbeat & Revocation
Every `ws_heartbeat_seconds` (default `25.0s`), the server:
1. Checks `now < ticket.exp`, `not is_jti_hash_revoked(jti_hash)`, and `not is_user_token_revoked_by_timestamp(user_id, iat)`. On failure, it closes with `4401`.
2. Enqueues `{"event_type":"HEARTBEAT","zone_id":zone_id,"schema_version":1}` so idle proxies/NATs keep the TCP connection alive and dead peers surface quickly.

