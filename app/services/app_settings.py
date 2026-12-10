from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import AppSetting
from app.statuses import ShipmentStatus

NOTIFY_STATUSES_KEY = "notify_statuses"


async def get_notify_statuses(session: AsyncSession) -> set[ShipmentStatus]:
    setting = await session.get(AppSetting, NOTIFY_STATUSES_KEY)
    raw = setting.value if setting is not None else get_settings().notify_statuses
    result = set()
    for item in raw:
        try:
            result.add(ShipmentStatus(item))
        except ValueError:
            continue
    return result


async def set_notify_statuses(session: AsyncSession, statuses: list[ShipmentStatus]) -> set[ShipmentStatus]:
    values = sorted({str(status) for status in statuses})
    setting = await session.get(AppSetting, NOTIFY_STATUSES_KEY)
    if setting is None:
        session.add(AppSetting(key=NOTIFY_STATUSES_KEY, value=values))
    else:
        setting.value = values
    await session.commit()
    return {ShipmentStatus(value) for value in values}
