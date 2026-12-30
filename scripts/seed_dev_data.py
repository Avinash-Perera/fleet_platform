"""Idempotent development data seeder for FleetPulse.

Usage:
    uv run python scripts/seed_dev_data.py

Passwords are read from environment variables with local-only dev defaults:
    - FLEETPULSE_SEED_ADMIN_PASSWORD
    - FLEETPULSE_SEED_CMB_DISPATCHER_PASSWORD
    - FLEETPULSE_SEED_KDY_DISPATCHER_PASSWORD
    - FLEETPULSE_SEED_DRIVER_PASSWORD
    - FLEETPULSE_SEED_ANALYST_PASSWORD
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from datetime import UTC, datetime

from fleetpulse.config import get_settings
from fleetpulse.domain.interfaces import DispatchRepository, UserRepository
from fleetpulse.domain.models import DeliveryZone, Driver, UserAccount, UserRole
from fleetpulse.repositories.database import create_engine_from_settings, create_session_factory
from fleetpulse.repositories.postgres_dispatch_repo import PostgresDispatchRepository
from fleetpulse.repositories.postgres_user_repo import PostgresUserRepository
from fleetpulse.services.jwt_auth_service import JwtAuthService


@dataclass(slots=True)
class SeedReport:
    created: list[str]
    existing: list[str]


_DEFAULT_ZONES: tuple[DeliveryZone, ...] = (
    DeliveryZone(
        zone_id="CMB-01",
        name="Colombo Central",
        region="Western Province",
        sla_target_minutes=90,
    ),
    DeliveryZone(
        zone_id="KDY-01",
        name="Kandy City",
        region="Central Province",
        sla_target_minutes=120,
    ),
)

_DEFAULT_DRIVERS: tuple[Driver, ...] = (
    Driver(driver_id="DRV-CMB-01", name="Nimal Perera", zone_id="CMB-01", max_capacity_kg=120.0),
    Driver(driver_id="DRV-CMB-02", name="Kasun Silva", zone_id="CMB-01", max_capacity_kg=150.0),
    Driver(driver_id="DRV-KDY-01", name="Saman Bandara", zone_id="KDY-01", max_capacity_kg=100.0),
    Driver(
        driver_id="DRV-KDY-02",
        name="Tharindu Jayasinghe",
        zone_id="KDY-01",
        max_capacity_kg=120.0,
    ),
)


def _seed_user_specs() -> tuple[
    tuple[str, str, str, UserRole, frozenset[str], frozenset[str]], ...
]:
    return (
        (
            "USR-ADMIN-01",
            "admin@fleetpulse.local",
            os.getenv("FLEETPULSE_SEED_ADMIN_PASSWORD", "DevAdmin!2026"),
            UserRole.ADMIN,
            frozenset({"CMB-01", "KDY-01"}),
            frozenset({"dispatch:read", "dispatch:write", "triage:write", "optimize:write"}),
        ),
        (
            "USR-DISP-CMB-01",
            "dispatcher.cmb@fleetpulse.local",
            os.getenv("FLEETPULSE_SEED_CMB_DISPATCHER_PASSWORD", "DevCmbDisp!2026"),
            UserRole.DISPATCHER,
            frozenset({"CMB-01"}),
            frozenset({"dispatch:read", "dispatch:write", "triage:write", "optimize:write"}),
        ),
        (
            "USR-DISP-KDY-01",
            "dispatcher.kdy@fleetpulse.local",
            os.getenv("FLEETPULSE_SEED_KDY_DISPATCHER_PASSWORD", "DevKdyDisp!2026"),
            UserRole.DISPATCHER,
            frozenset({"KDY-01"}),
            frozenset({"dispatch:read", "dispatch:write", "triage:write", "optimize:write"}),
        ),
        (
            "USR-DRV-CMB-01",
            "driver.cmb@fleetpulse.local",
            os.getenv("FLEETPULSE_SEED_DRIVER_PASSWORD", "DevDriver!2026"),
            UserRole.DRIVER,
            frozenset({"CMB-01"}),
            frozenset({"dispatch:read"}),
        ),
        (
            "USR-ANALYST-01",
            "analyst@fleetpulse.local",
            os.getenv("FLEETPULSE_SEED_ANALYST_PASSWORD", "DevAnalyst!2026"),
            UserRole.ANALYST,
            frozenset(),
            frozenset({"dispatch:read"}),
        ),
    )


async def seed_data(
    dispatch_repo: DispatchRepository,
    user_repo: UserRepository,
    auth_service: JwtAuthService,
) -> SeedReport:
    """Insert dev zones, drivers, and users if absent; safe to execute repeatedly."""
    created: list[str] = []
    existing: list[str] = []
    now = datetime.now(UTC)

    for zone in _DEFAULT_ZONES:
        if await dispatch_repo.get_zone(zone.zone_id) is None:
            await dispatch_repo.create_zone(zone)
            created.append(f"zone:{zone.zone_id}")
        else:
            existing.append(f"zone:{zone.zone_id}")

    for driver in _DEFAULT_DRIVERS:
        if await dispatch_repo.get_driver(driver.driver_id) is None:
            await dispatch_repo.create_driver(driver)
            created.append(f"driver:{driver.driver_id}")
        else:
            existing.append(f"driver:{driver.driver_id}")

    for user_id, email, password, role, zones, scopes in _seed_user_specs():
        if await user_repo.get_by_email(email) is None:
            password_hash = await auth_service.hash_password_async(password)
            await user_repo.create_user(
                UserAccount(
                    user_id=user_id,
                    email=email,
                    password_hash=password_hash,
                    role=role,
                    created_at=now,
                    assigned_zones=zones,
                    scopes=scopes,
                    is_active=True,
                )
            )
            created.append(f"user:{email}")
        else:
            existing.append(f"user:{email}")

    return SeedReport(created=created, existing=existing)


async def _run_cli() -> None:
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    auth_service = JwtAuthService(settings)
    try:
        async with session_factory() as session:
            dispatch_repo = PostgresDispatchRepository(session)
            user_repo = PostgresUserRepository(session)
            report = await seed_data(dispatch_repo, user_repo, auth_service)
            await session.commit()
    finally:
        await engine.dispose()

    for item in report.created:
        print(f"CREATED {item}")
    for item in report.existing:
        print(f"EXISTS  {item}")
    print(f"Done: {len(report.created)} created, {len(report.existing)} already existed.")


def main() -> None:
    asyncio.run(_run_cli())


if __name__ == "__main__":
    main()
