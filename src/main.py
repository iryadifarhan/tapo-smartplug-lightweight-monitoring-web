"""FastAPI application and smart plug lifecycle."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.endpoints import router
from .config_manager import ConfigurationError, ConfigurationManager
from .smart_plug_manager import SmartPlugManager

STATIC_DIR = Path(__file__).parent / "static"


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
        manager = config.create_plug_manager()
        app.state.plug_manager = manager
        app.state.control_attempts = {}
        app.state.poller = asyncio.create_task(manager.poll())
        try:
            yield
        finally:
            await stop_monitor(app.state.plug_manager, app.state.poller)

    app = FastAPI(title="Smart Plug Web Monitor", lifespan=lifespan)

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
                raise HTTPException(status_code=400, detail=str(error)) from None
            manager = config.create_plug_manager()
            state = request.app.state
            await stop_monitor(state.plug_manager, state.poller)
            state.plug_manager = manager
            state.poller = asyncio.create_task(manager.poll())
            state.control_attempts = {}
            return {"configured_plugs": len(settings.smart_plugs)}

    app.include_router(router)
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
    )


if __name__ == "__main__":
    main()
