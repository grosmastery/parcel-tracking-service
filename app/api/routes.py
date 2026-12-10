from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_carrier_clients, require_api_key
from app.carriers.base import CarrierClient
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Shipment, WebhookDelivery
from app.schemas import (
    AtRiskShipmentOut,
    ImportResult,
    NotificationSettings,
    ShipmentCreate,
    ShipmentDetailOut,
    ShipmentOut,
    ShipmentRegistered,
    StatsOut,
    WebhookDeliveryOut,
)
from app.services.app_settings import get_notify_statuses, set_notify_statuses
from app.services.polling import poll_shipments
from app.services.shipments import import_csv, list_at_risk, register_shipment, search_shipments, utcnow
from app.services.stats import collect_stats
from app.statuses import Carrier

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])

MAX_CSV_BYTES = 10 * 1024 * 1024


async def _load_detail(session: AsyncSession, shipment_id: int) -> Shipment:
    shipment = await session.scalar(
        select(Shipment)
        .where(Shipment.id == shipment_id)
        .options(selectinload(Shipment.events))
        .execution_options(populate_existing=True)
    )
    if shipment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    return shipment


@router.post("/shipments", response_model=ShipmentRegistered, tags=["shipments"])
async def create_shipment(
    data: ShipmentCreate, session: AsyncSession = Depends(get_session)
) -> ShipmentRegistered:
    shipment, created = await register_shipment(session, data)
    return ShipmentRegistered(created=created, shipment=ShipmentOut.model_validate(shipment))


@router.post("/shipments/import", response_model=ImportResult, tags=["shipments"])
async def import_shipments(
    file: UploadFile = File(...), session: AsyncSession = Depends(get_session)
) -> ImportResult:
    content = await file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="CSV file is too large")
    try:
        return await import_csv(session, content)
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV must be UTF-8 encoded") from exc


@router.get("/shipments", response_model=list[ShipmentOut], tags=["support"])
async def find_shipments(
    tracking_number: str | None = None,
    order_number: str | None = None,
    phone: str | None = None,
    q: str | None = Query(default=None, description="Tracking number, order number or phone"),
    session: AsyncSession = Depends(get_session),
) -> list[Shipment]:
    if not any([tracking_number, order_number, phone, q]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide tracking_number, order_number, phone or q",
        )
    return await search_shipments(session, tracking_number, order_number, phone, q)


@router.get("/shipments/at-risk", response_model=list[AtRiskShipmentOut], tags=["support"])
async def at_risk_shipments(session: AsyncSession = Depends(get_session)) -> list[AtRiskShipmentOut]:
    now = utcnow()
    result = []
    for shipment in await list_at_risk(session):
        days = (now - shipment.at_office_since).total_seconds() / 86400 if shipment.at_office_since else 0
        item = ShipmentOut.model_validate(shipment).model_dump()
        result.append(AtRiskShipmentOut(**item, days_at_office=round(days, 1)))
    return result


@router.get("/shipments/{shipment_id}", response_model=ShipmentDetailOut, tags=["support"])
async def get_shipment(shipment_id: int, session: AsyncSession = Depends(get_session)) -> Shipment:
    return await _load_detail(session, shipment_id)


@router.post("/shipments/{shipment_id}/refresh", response_model=ShipmentDetailOut, tags=["support"])
async def refresh_shipment(
    shipment_id: int,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    clients: dict[Carrier, CarrierClient] = Depends(get_carrier_clients),
) -> Shipment:
    shipment = await session.get(Shipment, shipment_id)
    if shipment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found")
    client = clients[Carrier(shipment.carrier)]
    await poll_shipments(session, client, [shipment.id], settings, utcnow())
    return await _load_detail(session, shipment_id)


@router.get("/stats", response_model=StatsOut, tags=["support"])
async def stats(
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    session: AsyncSession = Depends(get_session),
) -> StatsOut:
    date_to = _aware(date_to) if date_to else utcnow()
    date_from = _aware(date_from) if date_from else date_to - timedelta(days=30)
    if date_from >= date_to:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="date_from must be before date_to")
    return await collect_stats(session, date_from, date_to)


@router.get("/settings/notifications", response_model=NotificationSettings, tags=["settings"])
async def read_notification_settings(session: AsyncSession = Depends(get_session)) -> NotificationSettings:
    return NotificationSettings(notify_statuses=sorted(await get_notify_statuses(session)))


@router.put("/settings/notifications", response_model=NotificationSettings, tags=["settings"])
async def update_notification_settings(
    data: NotificationSettings, session: AsyncSession = Depends(get_session)
) -> NotificationSettings:
    return NotificationSettings(notify_statuses=sorted(await set_notify_statuses(session, data.notify_statuses)))


@router.get("/webhooks/deliveries", response_model=list[WebhookDeliveryOut], tags=["webhooks"])
async def webhook_deliveries(
    delivery_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[WebhookDelivery]:
    statement = select(WebhookDelivery).order_by(WebhookDelivery.seq.desc()).limit(limit)
    if delivery_status:
        statement = statement.where(WebhookDelivery.status == delivery_status)
    return list((await session.scalars(statement)).all())


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
