"""Live PostgreSQL proofs: 50-client SKIP LOCKED, EXPLAIN ANALYZE index, concurrent keyset."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fleetpulse.domain.models import DeliveryZone, DispatchCommand, Driver, Parcel
from fleetpulse.repositories.postgres_dispatch_repo import (
    PostgresDispatchRepository,
    build_pending_parcels_page_statement,
)

NOW = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)


def _collect_plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [node]
    for child in node.get("Plans", ()):
        nodes.extend(_collect_plan_nodes(child))
    return nodes


@pytest.mark.integration
async def test_50_client_skip_locked_zero_double_dispatch(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        repo = PostgresDispatchRepository(session)
        await repo.create_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
        await repo.create_driver(Driver("DRV-1", "Nimal", "CMB-01", 200.0))
        for i in range(5):
            await repo.create_parcel(
                Parcel(
                    parcel_id=f"P-{i:02d}",
                    zone_id="CMB-01",
                    weight_kg=2.0,
                    delivery_fee=Decimal("100.00"),
                    sla_deadline=NOW + timedelta(hours=i + 1),
                    priority=(i % 5) + 1,
                )
            )
        await session.commit()

    async def _claim_worker(worker_idx: int) -> str | None:
        async with pg_session_factory() as session:
            repo = PostgresDispatchRepository(session)
            claimed = await repo.claim_next_parcel_for_zone("CMB-01", "DRV-1")
            if claimed is None:
                await session.rollback()
                return None
            await repo.record_dispatch_command(
                DispatchCommand(
                    command_id=f"CMD-{uuid.uuid4().hex[:12]}",
                    action="ASSIGN",
                    parcel_id=claimed.parcel_id,
                    driver_id="DRV-1",
                    issued_at=datetime.now(UTC),
                    reason=f"worker:{worker_idx}",
                )
            )
            await session.commit()
            return claimed.parcel_id

    results = await asyncio.gather(*(_claim_worker(i) for i in range(50)))
    claimed_ids = [pid for pid in results if pid is not None]
    assert len(claimed_ids) == 5
    assert len(set(claimed_ids)) == 5
    assert results.count(None) == 45

    async with pg_session_factory() as session:
        cmd_count = (
            await session.execute(
                text("SELECT count(*) FROM dispatch_commands WHERE action = 'ASSIGN'")
            )
        ).scalar_one()
    assert cmd_count == 5


@pytest.mark.integration
async def test_keyset_explain_analyze_uses_partial_index_without_sort(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        repo = PostgresDispatchRepository(session)
        await repo.create_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
        for i in range(2000):
            await repo.create_parcel(
                Parcel(
                    parcel_id=f"P-{i:04d}",
                    zone_id="CMB-01",
                    weight_kg=1.5,
                    delivery_fee=Decimal("50.00"),
                    sla_deadline=NOW + timedelta(minutes=i),
                    priority=(i % 5) + 1,
                )
            )
        await session.commit()

    async with pg_session_factory() as session:
        await session.execute(text("ANALYZE parcels"))
        await session.commit()

    async with pg_session_factory() as session:
        stmt = build_pending_parcels_page_statement("CMB-01", limit=50)
        compiled = stmt.compile(compile_kwargs={"literal_binds": True})
        explain_sql = text(f"EXPLAIN (ANALYZE, FORMAT JSON) {compiled}")
        plan_json = (await session.execute(explain_sql)).scalar_one()

    root_plan = plan_json[0]["Plan"]
    nodes = _collect_plan_nodes(root_plan)
    node_types = {n.get("Node Type") for n in nodes}
    index_names = {n.get("Index Name") for n in nodes if "Index Name" in n}
    assert "Sort" not in node_types
    assert "ix_parcels_pending_queue" in index_names


@pytest.mark.integration
async def test_concurrent_keyset_walk_has_no_duplicates(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        repo = PostgresDispatchRepository(session)
        await repo.create_zone(DeliveryZone("CMB-01", "Colombo", "Western"))
        await repo.create_driver(Driver("DRV-1", "Nimal", "CMB-01", 200.0))
        for i in range(40):
            await repo.create_parcel(
                Parcel(
                    parcel_id=f"PW-{i:03d}",
                    zone_id="CMB-01",
                    weight_kg=1.0,
                    delivery_fee=Decimal("20.00"),
                    sla_deadline=NOW + timedelta(minutes=i // 2),
                    priority=(i % 5) + 1,
                )
            )
        await session.commit()

    seen: list[str] = []

    async def _walk() -> None:
        cursor: str | None = None
        while True:
            async with pg_session_factory() as session:
                page = await PostgresDispatchRepository(session).list_pending_parcels_page(
                    "CMB-01", limit=5, cursor=cursor
                )
            seen.extend(p.parcel_id for p in page.items)
            if not page.has_more:
                break
            cursor = page.next_cursor
            await asyncio.sleep(0.005)

    async def _claim_some() -> None:
        for _ in range(10):
            async with pg_session_factory() as session:
                await PostgresDispatchRepository(session).claim_next_parcel_for_zone(
                    "CMB-01", "DRV-1"
                )
                await session.commit()
            await asyncio.sleep(0.005)

    await asyncio.gather(_walk(), _claim_some())
    assert len(seen) == len(set(seen))
