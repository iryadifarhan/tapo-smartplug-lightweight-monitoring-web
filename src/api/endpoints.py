"""REST endpoints for monitoring and controlling configured plugs."""

import csv
import logging
import sqlite3
from collections import deque
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, StrictStr

from ..electricity_estimate import (
    ElectricityEstimate,
    EstimatePeriod,
    calculate_estimate,
)
from ..electricity_tariff import TariffStorageError, TariffStore, parse_tariff
from ..energy_history import MAX_HISTORY_HOURS, EnergyHistory, EnergyStatistics
from ..logging_config import recent_logs
from ..models import ControlResult, PlugStatus
from ..smart_plug_manager import PlugControlError, SmartPlugManager

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)
CONTROL_WINDOW_SECONDS = 10
MAX_CONTROL_ATTEMPTS = 5


class ControlRequest(BaseModel):
    action: Literal["on", "off"]


class TariffUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tariff_idr_per_kwh: StrictStr


class TariffResponse(BaseModel):
    tariff_idr_per_kwh: str | None


class HealthStatus(BaseModel):
    status: Literal["ok", "degraded"]
    configured_plugs: int
    connected_plugs: int
    uptime_seconds: int


async def get_manager(request: Request) -> SmartPlugManager:
    return request.app.state.plug_manager


Manager = Annotated[SmartPlugManager, Depends(get_manager)]
HistoryHours = Annotated[int, Query(ge=1, le=MAX_HISTORY_HOURS)]


def get_history(request: Request) -> EnergyHistory:
    history: EnergyHistory | None = request.app.state.energy_history
    if history is None:
        raise HTTPException(status_code=404, detail="Energy history is disabled")
    return history


History = Annotated[EnergyHistory, Depends(get_history)]


def get_tariff_store(request: Request) -> TariffStore:
    return request.app.state.tariff_store


Tariffs = Annotated[TariffStore, Depends(get_tariff_store)]


def read_tariff(store: TariffStore) -> Decimal | None:
    try:
        return store.read()
    except TariffStorageError as error:
        logger.warning(
            "Unable to read saved tariff (%s)", type(error.__cause__).__name__
        )
        raise HTTPException(
            503, detail="Saved tariff is unavailable. Try again."
        ) from None


@router.get("/electricity/tariff")
def get_tariff(store: Tariffs, response: Response) -> TariffResponse:
    rate = read_tariff(store)
    response.headers["Cache-Control"] = "no-store"
    return TariffResponse(
        tariff_idr_per_kwh=format(rate, ".2f") if rate is not None else None
    )


@router.post("/electricity/tariff")
def update_tariff(
    body: TariffUpdate, store: Tariffs, response: Response
) -> TariffResponse:
    try:
        rate = parse_tariff(body.tariff_idr_per_kwh)
    except ValueError as error:
        raise HTTPException(400, detail=str(error)) from None
    try:
        store.write(rate)
    except TariffStorageError as error:
        logger.warning("Unable to save tariff (%s)", type(error.__cause__).__name__)
        raise HTTPException(
            503, detail="Tariff could not be saved. Try again."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return TariffResponse(tariff_idr_per_kwh=format(rate, ".2f"))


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


def _estimate_from_storage(
    request: Request,
    plug_id: str,
    period: EstimatePeriod,
    window_end: datetime,
    store: TariffStore,
) -> ElectricityEstimate:
    tariff = read_tariff(store)
    history: EnergyHistory | None = request.app.state.energy_history
    scan_lock = request.app.state.estimate_scan_lock
    if not scan_lock.acquire(blocking=False):
        raise HTTPException(503, detail="An estimate is loading. Try again shortly.")
    try:
        return calculate_estimate(
            history,
            plug_id,
            period,
            window_end,
            tariff,
            request.app.state.imported_energy_store,
        )
    except (OSError, csv.Error, sqlite3.Error, ValueError, InvalidOperation) as error:
        logger.warning("Unable to read estimate history (%s)", type(error).__name__)
        raise HTTPException(
            503, detail="Recorded usage is unavailable. Try again."
        ) from None
    finally:
        scan_lock.release()


@router.get("/plugs/{plug_id}/electricity-estimate")
async def electricity_estimate(
    plug_id: str,
    request: Request,
    response: Response,
    manager: Manager,
    store: Tariffs,
    period: EstimatePeriod = "daily",
) -> ElectricityEstimate:
    await plug_status(plug_id, manager)
    window_end = datetime.now(UTC)
    estimate = await run_in_threadpool(
        _estimate_from_storage, request, plug_id, period, window_end, store
    )
    response.headers["Cache-Control"] = "no-store"
    return estimate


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
