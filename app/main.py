"""Einstiegspunkt der Web-App."""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import categorizer
from .auth import DeviceAuthMiddleware
from .config import get_settings
from .db import init_db
from .logging_setup import setup_logging
from .storage import process_legacy_pending, upgrade_once
from .web import router as web_router

log = logging.getLogger(__name__)
BASE_DIR = Path(__file__).parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    setup_logging(settings.log_dir)
    if not settings.app_password:
        log.error("APP_PASSWORD ist nicht gesetzt – Anmeldung ist nicht möglich. Bitte in .env eintragen.")
    init_db()
    n = process_legacy_pending()
    if n:
        log.info("%d Bons aus der alten Warteschlange eingelesen", n)
    n = upgrade_once()
    if n:
        log.info("%d vorhandene PDF-Bons mit dem eBon-Leser neu eingelesen", n)
    categorizer.startup()
    log.info("Kassenbons gestartet")
    yield


def create_app() -> FastAPI:
    get_settings().ensure_dirs()
    app = FastAPI(title="Kassenbons", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(DeviceAuthMiddleware)
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    @app.get("/health")
    async def health():
        return JSONResponse({"status": "ok"})

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(BASE_DIR / "static" / "manifest.webmanifest", media_type="application/manifest+json")

    app.include_router(web_router)
    return app


app = create_app()
