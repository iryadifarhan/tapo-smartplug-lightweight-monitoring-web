"""REST endpoints for monitoring and controlling configured plugs."""

from collections import deque
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..energy_history import RETENTION_DAYS, EnergyHistory, EnergyStatistics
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
HistoryHours = Annotated[int, Query(ge=1, le=RETENTION_DAYS * 24)]


def get_history(request: Request) -> EnergyHistory:
    history: EnergyHistory | None = request.app.state.energy_history
    if history is None:
        raise HTTPException(status_code=404, detail="Energy history is disabled")
    return history


History = Annotated[EnergyHistory, Depends(get_history)]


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


@router.get("/plugs/{plug_id}/energy")
async def energy_statistics(
    plug_id: str, manager: Manager, history: History, hours: HistoryHours = 24
) -> EnergyStatistics:
    await plug_status(plug_id, manager)
    return await run_in_threadpool(history.statistics, plug_id, hours)


@router.get("/plugs/{plug_id}/energy.csv")
async def export_energy(
    plug_id: str, manager: Manager, history: History, hours: HistoryHours = 24
) -> StreamingResponse:
    await plug_status(plug_id, manager)
    return StreamingResponse(
        history.csv_rows(plug_id, hours),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="energy-history.csv"'},
    )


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
