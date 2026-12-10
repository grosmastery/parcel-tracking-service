from datetime import datetime

from sqlalchemy import extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Shipment
from app.schemas import StatsOut
from app.statuses import ShipmentStatus


def _count_between(column, date_from: datetime, date_to: datetime):
    return func.count().filter(column >= date_from, column < date_to)


async def collect_stats(session: AsyncSession, date_from: datetime, date_to: datetime) -> StatsOut:
    delivery_seconds = extract(
        "epoch", Shipment.received_at - func.coalesce(Shipment.shipped_at, Shipment.created_at)
    )
    statement = select(
        _count_between(Shipment.created_at, date_from, date_to).label("registered"),
        _count_between(Shipment.shipped_at, date_from, date_to).label("shipped"),
        _count_between(Shipment.received_at, date_from, date_to).label("delivered"),
        _count_between(Shipment.returned_at, date_from, date_to).label("returned"),
        func.avg(delivery_seconds)
        .filter(Shipment.received_at >= date_from, Shipment.received_at < date_to)
        .label("avg_delivery_seconds"),
        func.count().filter(Shipment.status == ShipmentStatus.AT_OFFICE.value).label("at_office"),
        func.count()
        .filter(Shipment.status == ShipmentStatus.AT_OFFICE.value, Shipment.return_risk.is_(True))
        .label("at_risk"),
    )
    row = (await session.execute(statement)).one()
    average_hours = None
    if row.avg_delivery_seconds is not None:
        average_hours = round(float(row.avg_delivery_seconds) / 3600, 2)
    return StatsOut(
        date_from=date_from,
        date_to=date_to,
        registered=row.registered,
        shipped=row.shipped,
        delivered=row.delivered,
        returned=row.returned,
        average_delivery_hours=average_hours,
        currently_at_office=row.at_office,
        currently_at_risk=row.at_risk,
    )
