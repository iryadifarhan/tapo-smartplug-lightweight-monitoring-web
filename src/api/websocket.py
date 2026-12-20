"""Send live status snapshots to dashboard clients as JSON."""

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder

from ..models import PlugStatus
from ..smart_plug_manager import SmartPlugManager

router = APIRouter()


@router.websocket("/ws/updates")
async def updates(socket: WebSocket) -> None:
    origin = socket.headers.get("origin")
    scheme = "https" if socket.url.scheme == "wss" else "http"
    if origin and origin != f"{scheme}://{socket.url.netloc}":
        await socket.close(code=1008)
        return

    await socket.accept()
    credentials = socket.app.state.web_credentials
    previous: dict[str, PlugStatus] | None = None
    try:
        while True:
            if credentials != socket.app.state.web_credentials:
                await socket.close(code=1008)
                return
            manager: SmartPlugManager = socket.app.state.plug_manager
            current = {status.plug_id: status for status in manager.list_statuses()}
            if previous is not None and current.keys() != previous.keys():
                await socket.send_json({"event": "configuration_changed"})
            for plug_id, status in current.items():
                if previous is None or previous.get(plug_id) != status:
                    await socket.send_json(jsonable_encoder(status))
            previous = current

            try:
                async with asyncio.timeout(1):
                    message = await socket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
            except TimeoutError:
                continue
    except WebSocketDisconnect:
        return
