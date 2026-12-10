import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api.routes import router
from app.carriers.registry import build_carrier_clients
from app.config import get_settings
from app.db import dispose_engine, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    await init_db()
    async with httpx.AsyncClient(timeout=settings.carrier_request_timeout_seconds) as http:
        app.state.carrier_clients = build_carrier_clients(settings, http)
        yield
    await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(title="Parcel Tracking Service", version="1.0.0", lifespan=lifespan)
    app.include_router(router)

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
