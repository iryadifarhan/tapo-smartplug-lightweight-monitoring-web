"""REST endpoints for monitoring and controlling configured plugs."""

from collections import deque
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..logging_config import recent_logs
from ..models import ControlResult, PlugStatus
from ..smart_plug_manager import PlugControlError, SmartPlugManager

router = APIRouter(prefix="/api")
CONTROL_WINDOW_SECONDS = 10
MAX_CONTROL_ATTEMPTS = 5


class ControlRequest(BaseModel):
    action: Literal["on", "off"]


class HealthStatus(BaseModel):
    status: Literal["ok", "degraded"]
    configured_plugs: int
    connected_plugs: int
    uptime_seconds: int


async def get_manager(request: Request) -> SmartPlugManager:
    return request.app.state.plug_manager


Manager = Annotated[SmartPlugManager, Depends(get_manager)]


@router.get("/health")
async def health(request: Request, manager: Manager) -> HealthStatus:
    statuses = manager.list_statuses()
    connected = sum(status.connection_ok for status in statuses)
    return HealthStatus(
        status="ok" if connected == len(statuses) else "degraded",
        configured_plugs=len(statuses),
        connected_plugs=connected,
        uptime_seconds=int(monotonic() - request.app.state.started_at),
    )


@router.get("/logs")
def logs(request: Request) -> list[dict[str, str]]:
    return recent_logs(request.app.state.log_file)


@router.get("/plugs")
async def list_plugs(manager: Manager) -> list[PlugStatus]:
    return manager.list_statuses()


@router.get("/plugs/{plug_id}/status")
async def plug_status(plug_id: str, manager: Manager) -> PlugStatus:
    try:
        return await manager.get_status(plug_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Smart plug not found") from None


@router.post("/plugs/{plug_id}/control")
async def control_plug(
    plug_id: str, body: ControlRequest, request: Request, manager: Manager
) -> ControlResult:
    await plug_status(plug_id, manager)
    attempts: deque[float] = request.app.state.control_attempts.setdefault(
        plug_id, deque()
    )
    now = monotonic()
    while attempts and now - attempts[0] >= CONTROL_WINDOW_SECONDS:
        attempts.popleft()
    if len(attempts) >= MAX_CONTROL_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many control requests")
    attempts.append(now)

    try:
        return await manager.control_plug(plug_id, body.action)
    except PlugControlError as error:
        raise HTTPException(status_code=500, detail=str(error)) from None
