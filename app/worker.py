import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable

import httpx

from app.carriers.base import CarrierClient
from app.carriers.registry import build_carrier_clients
from app.config import Settings, get_settings
from app.db import dispose_engine, get_sessionmaker, init_db
from app.services.delivery import dispatch_webhooks, send_pending_emails
from app.services.polling import poll_carrier_once
from app.services.reminders import process_pickup_reminders
from app.services.shipments import utcnow

logger = logging.getLogger("worker")


async def run_periodically(name: str, interval: float, job: Callable[[], Awaitable[object]], stop: asyncio.Event) -> None:
    logger.info("Started %s loop every %.1fs", name, interval)
    while not stop.is_set():
        try:
            result = await job()
            if result:
                logger.info("%s: %s", name, result)
        except Exception:
            logger.exception("%s iteration failed", name)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def build_jobs(
    settings: Settings, clients: dict, http: httpx.AsyncClient
) -> list[tuple[str, float, Callable[[], Awaitable[object]]]]:
    sessionmaker = get_sessionmaker()

    def poll_job(client: CarrierClient) -> Callable[[], Awaitable[object]]:
        async def job() -> object:
            changed = await poll_carrier_once(sessionmaker, client, settings, utcnow())
            return {"changed": changed} if changed else None

        return job

    async def reminders_job() -> object:
        async with sessionmaker() as session:
            result = await process_pickup_reminders(session, settings, utcnow())
        return result if any(result.values()) else None

    async def emails_job() -> object:
        async with sessionmaker() as session:
            sent = await send_pending_emails(session, settings, utcnow())
        return {"sent": sent} if sent else None

    async def webhooks_job() -> object:
        async with sessionmaker() as session:
            result = await dispatch_webhooks(session, http, settings, utcnow())
        return result if any(result.values()) else None

    jobs = [(f"poll:{carrier}", settings.poller_tick_seconds, poll_job(client)) for carrier, client in clients.items()]
    jobs += [
        ("reminders", settings.reminder_tick_seconds, reminders_job),
        ("emails", settings.email_tick_seconds, emails_job),
        ("webhooks", settings.webhook_tick_seconds, webhooks_job),
    ]
    return jobs


async def wait_for_database(attempts: int = 30) -> None:
    for attempt in range(1, attempts + 1):
        try:
            await init_db()
            return
        except Exception as exc:
            if attempt == attempts:
                raise
            logger.warning("Database is not ready (%s), retrying", exc)
            await asyncio.sleep(2)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    await wait_for_database()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    async with httpx.AsyncClient(timeout=settings.carrier_request_timeout_seconds) as http:
        clients = build_carrier_clients(settings, http)
        jobs = build_jobs(settings, clients, http)
        await asyncio.gather(*(run_periodically(name, interval, job, stop) for name, interval, job in jobs))
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
