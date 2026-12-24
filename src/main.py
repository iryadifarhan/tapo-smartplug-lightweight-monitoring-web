"""FastAPI application and smart plug lifecycle."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import SplitResult

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .api.endpoints import router
from .api.websocket import router as websocket_router
from .config_manager import ConfigurationError, ConfigurationManager
from .electricity_tariff import TariffStore
from .energy_history import EnergyHistory
from .imported_energy import ImportedEnergyStore
from .logging_config import application_logging, get_log_file
from .models import AppSettings
from .notifications import WebhookNotifier
from .scheduling import PlugScheduler
from .smart_plug_manager import SmartPlugManager
from .web_auth import BasicAuthMiddleware

STATIC_DIR = Path(__file__).parent / "static"
logger = logging.getLogger("src.main")


async def run_monitor(
    manager: SmartPlugManager,
    settings: AppSettings,
    history: EnergyHistory | None,
    notifier: WebhookNotifier | None,
) -> None:
    async with asyncio.TaskGroup() as workers:
        workers.create_task(manager.poll())
        if settings.schedules:
            scheduler = PlugScheduler(
                manager, settings.schedules, settings.schedule_timezone
            )
            workers.create_task(scheduler.run())
        if history is not None:
            workers.create_task(history.collect(manager))
        if notifier is not None:
            workers.create_task(notifier.run())


def start_monitor(
    app: FastAPI,
    manager: SmartPlugManager,
    settings: AppSettings,
    webhook: SplitResult | None,
) -> None:
    history = (
        EnergyHistory(settings.data_directory) if settings.energy_history else None
    )
    notifier = WebhookNotifier(webhook) if webhook else None
    if notifier is not None:
        manager.set_status_listener(notifier.observe)
    app.state.energy_history = history
    app.state.poller = asyncio.create_task(
        run_monitor(manager, settings, history, notifier)
    )


async def stop_monitor(manager: SmartPlugManager, poller: asyncio.Task[None]) -> None:
    poller.cancel()
    try:
        with suppress(asyncio.CancelledError):
            await poller
    finally:
        await manager.close()


def create_app(configuration: ConfigurationManager | None = None) -> FastAPI:
    config = configuration or ConfigurationManager()
    reload_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            settings = config.load()
        except ConfigurationError as error:
            with application_logging():
                logger.error("Startup configuration error: %s", error)
            raise
        app.state.log_file = get_log_file(settings.log_directory)
        with application_logging(app.state.log_file) as app_logger:
            app_logger.setLevel(settings.log_level.upper())
            manager = config.create_plug_manager()
            app.state.started_at = monotonic()
            app.state.plug_manager = manager
            app.state.web_credentials = config.web_credentials()
            app.state.control_attempts = {}
            app.state.tariff_store = TariffStore()
            app.state.imported_energy_store = ImportedEnergyStore()
            app.state.estimate_scan_lock = Lock()
            start_monitor(app, manager, settings, config.webhook())
            logger.info(
                "Monitor started with %d configured plugs", len(settings.smart_plugs)
            )
            try:
                yield
            finally:
                await stop_monitor(app.state.plug_manager, app.state.poller)
                logger.info("Monitor stopped")

    app = FastAPI(title="Smart Plug Web Monitor", lifespan=lifespan)
    app.add_middleware(BasicAuthMiddleware)

    @app.middleware("http")
    async def log_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", "unmatched")
        logger.info(
            "HTTP request",
            extra={
                "method": request.method,
                "route": route,
                "status": response.status_code,
            },
        )
        return response

    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": "Invalid request"})

    @app.post("/api/config/reload")
    async def reload_config(request: Request) -> dict[str, int]:
        async with reload_lock:
            try:
                settings = config.load()
            except ConfigurationError as error:
                logger.warning("Configuration reload failed: %s", error)
                raise HTTPException(status_code=400, detail=str(error)) from None
            manager = config.create_plug_manager()
            state = request.app.state
            await stop_monitor(state.plug_manager, state.poller)
            state.plug_manager = manager
            state.web_credentials = config.web_credentials()
            start_monitor(request.app, manager, settings, config.webhook())
            state.control_attempts = {}
            logging.getLogger("src").setLevel(settings.log_level.upper())
            logger.info("Configuration reloaded")
            return {"configured_plugs": len(settings.smart_plugs)}

    app.include_router(router)
    app.include_router(websocket_router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()


def main() -> None:
    configuration = ConfigurationManager()
    settings = configuration.load()
    uvicorn.run(
        create_app(configuration),
        host="0.0.0.0",
        port=settings.web_port,
        log_level=settings.log_level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    main()
