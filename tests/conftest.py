import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://parcel:parcel@localhost:55433/parcel_test")
os.environ["API_KEYS"] = "test-key"
os.environ["NOVAPOSHTA_API_URL"] = "https://np.test/v2.0/json/"
os.environ["NOVAPOSHTA_API_KEY"] = "test-np-key"
os.environ["NOVAPOSHTA_MIN_REQUEST_INTERVAL_SECONDS"] = "0"
os.environ["UKRPOSHTA_API_URL"] = "https://up.test/status-tracking/0.0.1"
os.environ["UKRPOSHTA_API_TOKEN"] = "test-up-token"
os.environ["UKRPOSHTA_MIN_REQUEST_INTERVAL_SECONDS"] = "0"
os.environ["WEBHOOK_URL"] = "https://shop.test/webhooks/parcels"
os.environ["WEBHOOK_SECRET"] = "test-secret"
os.environ["NOTIFY_STATUSES"] = "in_transit,at_office"

import httpx
import pytest
from sqlalchemy import text

from app.carriers.registry import build_carrier_clients
from app.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import Base

NP_URL = "https://np.test/v2.0/json/"
UP_URL = "https://up.test/status-tracking/0.0.1/statuses/last"


@pytest.fixture(scope="session")
def settings():
    return get_settings()


@pytest.fixture(scope="session", autouse=True)
async def database():
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


@pytest.fixture(autouse=True)
async def clean_tables(database):
    yield
    async with get_engine().begin() as conn:
        tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def session():
    async with get_sessionmaker()() as session:
        yield session


@pytest.fixture
def sessionmaker():
    return get_sessionmaker()


@pytest.fixture
async def http():
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture
def clients(settings, http):
    return build_carrier_clients(settings, http)


@pytest.fixture
async def api(clients):
    app = create_app()
    app.state.carrier_clients = clients
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", headers={"X-API-Key": "test-key"}
    ) as client:
        yield client
