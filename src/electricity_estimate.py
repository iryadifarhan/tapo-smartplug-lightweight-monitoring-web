"""Estimate electricity costs over rolling windows of recorded power samples."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from math import isfinite
from typing import Literal

from .energy_history import MAX_SAMPLE_GAP, RETENTION_DAYS, EnergyHistory

EstimatePeriod = Literal["daily", "weekly", "monthly"]
DataStatus = Literal["history_disabled", "insufficient_data", "partial", "available"]
_PERIOD_HOURS = {"daily": 24, "weekly": 168, "monthly": 720}
_GAP = timedelta(seconds=MAX_SAMPLE_GAP)
_MICROSECOND = timedelta(microseconds=1)
_WATT_MICROSECONDS_PER_KWH = 3_600_000_000_000
_MICROSECONDS_PER_SECOND = 1_000_000


@dataclass(frozen=True, slots=True)
class ElectricityEstimate:
    period: EstimatePeriod
    window_start: datetime
    window_end: datetime
    data_status: DataStatus
    covered_seconds: float = 0
    energy_kwh: float | None = None
    tariff_idr_per_kwh: str | None = None
    estimated_cost_idr: int | None = None


def _parse_power(value: str) -> Decimal | None:
    try:
        power = Decimal(value)
    except InvalidOperation:
        return None
    if not power.is_finite() or power < 0:
        return None
    # Stored readings come from floats. Discard values outside that range.
    as_float = float(power)
    if not isfinite(as_float) or (as_float == 0 and power != 0):
        return None
    return power


def calculate_estimate(
    history: EnergyHistory | None,
    plug_id: str,
    period: EstimatePeriod,
    window_end: datetime,
    tariff: Decimal | None,
) -> ElectricityEstimate:
    window_start = window_end - timedelta(hours=_PERIOD_HOURS[period])
    tariff_text = format(tariff, ".2f") if tariff is not None else None
    if history is None:
        return ElectricityEstimate(
            period,
            window_start,
            window_end,
            "history_disabled",
            tariff_idr_per_kwh=tariff_text,
        )

    lookback_start = window_start - _GAP
    oldest_day = window_end.date() - timedelta(days=RETENTION_DAYS)
    first_day = max(lookback_start.date(), oldest_day)
    last_timestamp = None
    previous_power = None
    coverage_start = coverage_end = None
    partial = False
    covered_microseconds = 0
    watt_microseconds = Decimal(0)

    for raw_timestamp, raw_power in history.power_rows(
        plug_id, first_day, window_end.date()
    ):
        try:
            stamp = datetime.fromisoformat(raw_timestamp)
        except ValueError:
            continue
        if stamp.tzinfo is None or not lookback_start <= stamp <= window_end:
            continue
        if last_timestamp is not None and stamp <= last_timestamp:
            continue
        previous_timestamp = last_timestamp
        earlier_power = previous_power
        last_timestamp = stamp
        previous_power = _parse_power(raw_power)
        if (
            previous_power is None
            or earlier_power is None
            or previous_timestamp is None
            or stamp <= window_start
            or stamp - previous_timestamp > _GAP
        ):
            continue

        start = max(previous_timestamp, window_start)
        microseconds = (stamp - start) // _MICROSECOND
        covered_microseconds += microseconds
        watt_microseconds += earlier_power * microseconds
        if coverage_start is None:
            coverage_start = start
        if coverage_end is not None and start > coverage_end:
            partial = True
        coverage_end = stamp

    if coverage_start is None or coverage_end is None:
        return ElectricityEstimate(
            period,
            window_start,
            window_end,
            "insufficient_data",
            tariff_idr_per_kwh=tariff_text,
        )

    partial = (
        partial
        or coverage_start - window_start > _GAP
        or window_end - coverage_end > _GAP
    )
    energy_kwh = watt_microseconds / _WATT_MICROSECONDS_PER_KWH
    estimated_cost = None
    if tariff is not None:
        cost = watt_microseconds * tariff / _WATT_MICROSECONDS_PER_KWH
        estimated_cost = int(cost.to_integral_value(rounding=ROUND_HALF_UP))
    return ElectricityEstimate(
        period=period,
        window_start=window_start,
        window_end=window_end,
        data_status="partial" if partial else "available",
        covered_seconds=covered_microseconds / _MICROSECONDS_PER_SECOND,
        energy_kwh=float(energy_kwh),
        tariff_idr_per_kwh=tariff_text,
        estimated_cost_idr=estimated_cost,
    )
