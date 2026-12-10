import csv
import io
from datetime import datetime, timezone

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Shipment
from app.phone import normalize_phone
from app.schemas import ImportResult, ImportRowError, ShipmentCreate
from app.statuses import ShipmentStatus

CSV_FIELD_ALIASES = {
    "carrier": "carrier",
    "tracking_number": "tracking_number",
    "ttn": "tracking_number",
    "tracking": "tracking_number",
    "order_number": "order_number",
    "order": "order_number",
    "order_id": "order_number",
    "phone": "customer_phone",
    "customer_phone": "customer_phone",
    "email": "customer_email",
    "customer_email": "customer_email",
}

MAX_SEARCH_RESULTS = 100


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def register_shipment(session: AsyncSession, data: ShipmentCreate) -> tuple[Shipment, bool]:
    now = utcnow()
    values = {
        "carrier": str(data.carrier),
        "tracking_number": data.tracking_number,
        "order_number": data.order_number,
        "customer_phone": data.customer_phone,
        "customer_email": data.customer_email,
        "status": ShipmentStatus.CREATED.value,
        "status_changed_at": now,
        "tracking_active": True,
        "return_risk": False,
        "next_poll_at": now,
    }
    statement = (
        insert(Shipment)
        .values(**values)
        .on_conflict_do_update(
            constraint="uq_shipments_carrier_tracking",
            set_={
                "order_number": data.order_number,
                "customer_phone": func.coalesce(data.customer_phone, Shipment.customer_phone),
                "customer_email": func.coalesce(data.customer_email, Shipment.customer_email),
                "updated_at": now,
            },
        )
        .returning(Shipment.id, (Shipment.created_at == Shipment.updated_at).label("inserted"))
    )
    row = (await session.execute(statement)).one()
    await session.commit()
    shipment = await session.get(Shipment, row.id, populate_existing=True)
    return shipment, bool(row.inserted)


async def import_csv(session: AsyncSession, content: bytes) -> ImportResult:
    text = content.decode("utf-8-sig")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    created = updated = 0
    errors: list[ImportRowError] = []
    for index, raw_row in enumerate(reader, start=2):
        row = {}
        for key, value in raw_row.items():
            if key is None:
                continue
            field = CSV_FIELD_ALIASES.get(key.strip().lower())
            if field:
                row[field] = (value or "").strip() or None
        try:
            data = ShipmentCreate(**row)
        except ValidationError as exc:
            message = "; ".join(
                f"{'.'.join(str(part) for part in error['loc']) or 'row'}: {error['msg']}"
                for error in exc.errors()
            )
            errors.append(ImportRowError(row=index, error=message))
            continue
        _, is_new = await register_shipment(session, data)
        if is_new:
            created += 1
        else:
            updated += 1
    return ImportResult(created=created, updated=updated, failed=len(errors), errors=errors)


async def search_shipments(
    session: AsyncSession,
    tracking_number: str | None = None,
    order_number: str | None = None,
    phone: str | None = None,
    query: str | None = None,
) -> list[Shipment]:
    statement = select(Shipment)
    conditions = []
    if tracking_number:
        conditions.append(Shipment.tracking_number == tracking_number.replace(" ", ""))
    if order_number:
        conditions.append(Shipment.order_number == order_number.strip())
    if phone:
        conditions.append(Shipment.customer_phone == normalize_phone(phone))
    for condition in conditions:
        statement = statement.where(condition)
    if query:
        cleaned = query.strip().replace(" ", "")
        options = [Shipment.tracking_number == cleaned, Shipment.order_number == query.strip()]
        normalized = normalize_phone(query)
        if normalized:
            options.append(Shipment.customer_phone == normalized)
        statement = statement.where(or_(*options))
    if not conditions and not query:
        return []
    statement = statement.order_by(Shipment.created_at.desc()).limit(MAX_SEARCH_RESULTS)
    return list((await session.scalars(statement)).all())


async def list_at_risk(session: AsyncSession) -> list[Shipment]:
    statement = (
        select(Shipment)
        .where(Shipment.return_risk.is_(True), Shipment.status == ShipmentStatus.AT_OFFICE.value)
        .order_by(Shipment.at_office_since.asc())
    )
    return list((await session.scalars(statement)).all())
