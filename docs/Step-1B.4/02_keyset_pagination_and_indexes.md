# 02 — Keyset Pagination & Partial Dispatch Indexes

Sources: `migrations/versions/0002_dispatch_hardening.py`, `repositories/orm_models.py`, `repositories/postgres_dispatch_repo.py`, `services/cursor_codec.py`.

## Why Offset Pagination Breaks Dispatch Queues
`OFFSET N LIMIT M` has two fatal flaws on hot queues:
1. **O(N + M) work:** PostgreSQL still scans and discards `N` index/heap rows for every page.
2. **Drift under concurrent claims:** While a dispatcher pages from page 1 to page 2, another dispatcher claims rows from page 1. The offset shifts left and parcels are silently skipped or duplicated.

**Keyset (seek) pagination** anchors the next page to the last row seen `(priority, sla_deadline, parcel_id)`:
- O(log N + M) index seek directly to the resume position.
- Zero duplicates and zero skipped rows from concurrent head claims.

## Why Mixed Sort Directions Need the Expanded Predicate
The dispatch queue order is:
```sql
ORDER BY priority DESC, sla_deadline ASC, parcel_id ASC
```
Because `priority` sorts `DESC` while `sla_deadline` and `parcel_id` sort `ASC`, a single row-value comparison `(priority, sla_deadline, parcel_id) > (...)` is **invalid**. Instead, SQL expands the lexicographic boundary explicitly:

```sql
WHERE zone_id = :zone_id
  AND status = 'PENDING'
  AND (
      priority < :p
      OR (
          priority = :p
          AND (
              sla_deadline > :d
              OR (sla_deadline = :d AND parcel_id > :id)
          )
      )
  )
ORDER BY priority DESC, sla_deadline ASC, parcel_id ASC
LIMIT :limit_plus_one;
```
Fetching `limit + 1` rows determines `has_more` with zero extra `COUNT(*)` query. The final tie-breaker `parcel_id ASC` makes ordering strictly total (no arbitrary ties).

## Matching Partial Sorted Index
Migration `0002_dispatch_hardening.py` replaces the full-table index with:

```sql
CREATE INDEX ix_parcels_pending_queue
    ON parcels (zone_id, priority DESC, sla_deadline ASC, parcel_id ASC)
    WHERE status = 'PENDING';
```
- **Partial (`WHERE status = 'PENDING'`):** Completed/assigned history stays out of the index, keeping it tiny and hot in RAM (`shared_buffers`).
- **Exact key order & directions:** Matches both `FOR UPDATE SKIP LOCKED` claims and keyset pagination forward scans with zero sort step.
- **Drops redundant `ix_parcels_zone_id`:** `zone_id` is already the leading column of `ix_parcels_pending_queue` (PostgreSQL still handles FK deletes/updates, and we add `ix_parcels_assigned_driver_id` for driver lookups).

## Zone Pending Summaries in SQL
`list_zones_with_pending_parcels` pushes both the `zone_ids` filter and per-zone limiting into PostgreSQL using `ROW_NUMBER() OVER (PARTITION BY parcels.zone_id ORDER BY priority DESC, sla_deadline ASC, parcel_id ASC)` filtered to `rn <= limit_per_zone`, eliminating unbounded Python slicing.

## Verifying With `EXPLAIN (ANALYZE, BUFFERS)`
After running `alembic upgrade head` and populating sample parcels:

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT parcel_id, zone_id, weight_kg, delivery_fee, currency, priority, sla_deadline, status, assigned_driver_id
FROM parcels
WHERE zone_id = 'CMB-01' AND status = 'PENDING'
ORDER BY priority DESC, sla_deadline ASC, parcel_id ASC
LIMIT 51;
```
Look for:
- `Index Scan using ix_parcels_pending_queue on parcels`
- **No** `Sort` node above the scan.
- Minimal `Buffers: shared hit=...` scaling with `LIMIT`, not total table size.

