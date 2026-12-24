"""Estimate costs from recorded power samples and imported kWh totals."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from math import isfinite
from typing import Literal

from .energy_history import MAX_SAMPLE_GAP, RETENTION_DAYS, EnergyHistory
from .imported_energy import EnergyBucket, ImportedEnergyStore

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
    imported_seconds: float = 0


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


def _power_intervals(
    history: EnergyHistory,
    plug_id: str,
    window_start: datetime,
    window_end: datetime,
) -> Iterator[tuple[datetime, datetime, Decimal]]:
    lookback_start = window_start - _GAP
    oldest_day = window_end.date() - timedelta(days=RETENTION_DAYS)
    first_day = max(lookback_start.date(), oldest_day)
    last_timestamp = None
    previous_power = None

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

        yield max(previous_timestamp, window_start), stamp, earlier_power


def _usage_intervals(
    power: Iterator[tuple[datetime, datetime, Decimal]],
    imported: list[EnergyBucket],
) -> Iterator[tuple[datetime, datetime, Decimal, bool]]:
    buckets = iter(imported)
    upcoming = next(buckets, None)
    imported_through = None
    for start, end, watts in power:
        if imported_through is not None:
            start = max(start, imported_through)
        while upcoming is not None and upcoming.start < end:
            if start < upcoming.start:
                yield start, upcoming.start, watts, False
            yield upcoming.start, upcoming.end, upcoming.kwh, True
            imported_through = upcoming.end
            start = max(start, imported_through)
            upcoming = next(buckets, None)
        if start < end:
            yield start, end, watts, False

    if upcoming is not None:
        yield upcoming.start, upcoming.end, upcoming.kwh, True
    for bucket in buckets:
        yield bucket.start, bucket.end, bucket.kwh, True


def calculate_estimate(
    history: EnergyHistory | None,
    plug_id: str,
    period: EstimatePeriod,
    window_end: datetime,
    tariff: Decimal | None,
    imported_store: ImportedEnergyStore | None = None,
) -> ElectricityEstimate:
    window_start = window_end - timedelta(hours=_PERIOD_HOURS[period])
    tariff_text = format(tariff, ".2f") if tariff is not None else None
    imported = (
        imported_store.for_window(plug_id, window_start, window_end)
        if imported_store is not None else []
    )
    if history is None and not imported:
        return ElectricityEstimate(
            period,
            window_start,
            window_end,
            "history_disabled",
            tariff_idr_per_kwh=tariff_text,
        )

    power = (
        _power_intervals(history, plug_id, window_start, window_end)
        if history is not None else iter(())
    )
    coverage_start = coverage_end = None
    partial = False
    covered_microseconds = 0
    imported_microseconds = 0
    watt_microseconds = Decimal(0)
    for start, end, amount, is_imported in _usage_intervals(power, imported):
        microseconds = (end - start) // _MICROSECOND
        covered_microseconds += microseconds
        if is_imported:
            imported_microseconds += microseconds
            watt_microseconds += amount * _WATT_MICROSECONDS_PER_KWH
        else:
            watt_microseconds += amount * microseconds
        if coverage_start is None:
            coverage_start = start
        if coverage_end is not None and start > coverage_end:
            partial = True
        coverage_end = end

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
        imported_seconds=imported_microseconds / _MICROSECONDS_PER_SECOND,
    )
