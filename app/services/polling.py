import logging
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.carriers.base import CarrierClient, CarrierError, TrackingRequest
from app.config import Settings
from app.models import Shipment
from app.services.app_settings import get_notify_statuses
from app.services.tracking import apply_tracking_result
from app.statuses import Carrier

logger = logging.getLogger(__name__)


async def claim_due_shipments(
    session: AsyncSession, carrier: Carrier, limit: int, settings: Settings, now: datetime
) -> list[int]:
    rows = await session.scalars(
        select(Shipment)
        .where(
            Shipment.carrier == carrier.value,
            Shipment.tracking_active.is_(True),
            Shipment.next_poll_at <= now,
        )
        .order_by(Shipment.next_poll_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    shipments = rows.all()
    lease_until = now + timedelta(minutes=settings.poll_error_backoff_minutes)
    for shipment in shipments:
        shipment.next_poll_at = lease_until
    await session.commit()
    return [shipment.id for shipment in shipments]


async def poll_shipments(
    session: AsyncSession,
    client: CarrierClient,
    shipment_ids: Sequence[int],
    settings: Settings,
    now: datetime,
) -> int:
    if not shipment_ids:
        return 0
    shipments = list(
        (await session.scalars(select(Shipment).where(Shipment.id.in_(shipment_ids)).with_for_update())).all()
    )
    requests = [TrackingRequest(s.tracking_number, s.customer_phone) for s in shipments]
    try:
        results = await client.track(requests)
    except CarrierError as exc:
        logger.warning("Carrier %s request failed: %s", client.carrier, exc)
        retry_at = now + timedelta(minutes=settings.poll_error_backoff_minutes)
        for shipment in shipments:
            shipment.last_poll_error = str(exc)[:1000]
            shipment.next_poll_at = retry_at
        await session.commit()
        return 0
    notify_statuses = await get_notify_statuses(session)
    changed = 0
    for shipment in shipments:
        result = results.get(shipment.tracking_number)
        if result is None:
            continue
        if apply_tracking_result(session, shipment, result, settings, notify_statuses, now):
            changed += 1
    await session.commit()
    return changed


async def poll_carrier_once(
    sessionmaker: async_sessionmaker[AsyncSession],
    client: CarrierClient,
    settings: Settings,
    now: datetime,
    max_batches: int = 50,
) -> int:
    changed = 0
    for _ in range(max_batches):
        async with sessionmaker() as session:
            ids = await claim_due_shipments(session, client.carrier, client.batch_size, settings, now)
        if not ids:
            break
        async with sessionmaker() as session:
            changed += await poll_shipments(session, client, ids, settings, now)
        if len(ids) < client.batch_size:
            break
    return changed
