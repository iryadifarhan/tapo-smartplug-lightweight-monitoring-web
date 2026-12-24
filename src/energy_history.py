"""Bounded, file-backed power samples and estimated energy usage."""

import asyncio
import csv
import io
import logging
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import isfinite
from pathlib import Path

from .models import PlugStatus
from .smart_plug_manager import SmartPlugManager

logger = logging.getLogger(__name__)
DEFAULT_DATA_DIRECTORY = Path(__file__).resolve().parent.parent / "data"
MAX_HISTORY_HOURS = 168
RETENTION_DAYS = 31
MAX_SAMPLE_GAP = 20


@dataclass(frozen=True, slots=True)
class PowerSample:
    timestamp: datetime
    power_watts: float


@dataclass(frozen=True, slots=True)
class EnergyStatistics:
    sample_count: int
    average_watts: float | None
    peak_watts: float | None
    estimated_kwh: float
    recent_samples: list[PowerSample]


class EnergyHistory:
    def __init__(self, directory: str | None = None) -> None:
        self.directory = Path(directory) if directory else DEFAULT_DATA_DIRECTORY
        self._latest: dict[str, datetime] = {}
        self._pruned_on: date | None = None

    async def collect(self, manager: SmartPlugManager) -> None:
        while True:
            try:
                await asyncio.to_thread(self.record, manager.list_statuses())
            except OSError as error:
                logger.warning(
                    "Unable to store power readings (%s)", type(error).__name__
                )
            await asyncio.sleep(1)

    def _path(self, day: date) -> Path:
        return self.directory / f"power-{day.isoformat()}.csv"

    def record(self, statuses: Sequence[PlugStatus]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        today = datetime.now(UTC).date()
        self._prune(today)
        rows: dict[date, list[tuple[str, str, float]]] = {}
        for status in statuses:
            stamp = status.last_update.astimezone(UTC)
            previous = self._latest.get(status.plug_id)
            if not status.connection_ok or not isfinite(status.power_watts):
                continue
            if previous is not None and previous >= stamp:
                continue
            rows.setdefault(stamp.date(), []).append(
                (stamp.isoformat(), status.plug_id, status.power_watts)
            )
        for day, batch in rows.items():
            with self._path(day).open("a", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows(batch)
            self._latest.update(
                (plug_id, datetime.fromisoformat(timestamp))
                for timestamp, plug_id, _ in batch
            )

    def _prune(self, today: date) -> None:
        if today == self._pruned_on:
            return
        cutoff = today - timedelta(days=RETENTION_DAYS)
        for path in self.directory.glob("power-????-??-??.csv"):
            try:
                day = date.fromisoformat(path.stem.removeprefix("power-"))
            except ValueError:
                continue
            if day < cutoff:
                path.unlink(missing_ok=True)
        self._pruned_on = today

    def power_rows(
        self, plug_id: str, first_day: date, last_day: date
    ) -> Iterator[tuple[str, str]]:
        day = first_day
        while day <= last_day:
            path = self._path(day)
            day += timedelta(days=1)
            try:
                with path.open(encoding="utf-8", newline="") as stream:
                    for row in csv.reader(stream):
                        if len(row) == 3 and row[1] == plug_id:
                            yield row[0], row[2]
            except FileNotFoundError:
                continue

    def _samples(self, plug_id: str, since: datetime) -> Iterator[PowerSample]:
        today = datetime.now(UTC).date()
        for raw_timestamp, raw_power in self.power_rows(plug_id, since.date(), today):
            try:
                timestamp = datetime.fromisoformat(raw_timestamp)
                power = float(raw_power)
            except ValueError:
                continue
            if timestamp.tzinfo is not None and timestamp >= since and isfinite(power):
                yield PowerSample(timestamp, power)

    def statistics(self, plug_id: str, hours: int) -> EnergyStatistics:
        since = datetime.now(UTC) - timedelta(hours=hours)
        recent: deque[PowerSample] = deque(maxlen=60)
        watt_seconds = total = 0.0
        count = 0
        peak = None
        previous = None
        for sample in self._samples(plug_id, since):
            if previous is not None:
                elapsed = (sample.timestamp - previous.timestamp).total_seconds()
                if 0 < elapsed <= MAX_SAMPLE_GAP:
                    watt_seconds += previous.power_watts * elapsed
            count += 1
            total += sample.power_watts
            peak = sample.power_watts if peak is None else max(peak, sample.power_watts)
            previous = sample
            recent.append(sample)
        average = total / count if count else None
        return EnergyStatistics(
            count, average, peak, watt_seconds / 3_600_000, list(recent)
        )

    def csv_rows(self, plug_id: str, hours: int) -> Iterator[str]:
        yield "timestamp,plug_id,power_watts\r\n"
        since = datetime.now(UTC) - timedelta(hours=hours)
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        for sample in self._samples(plug_id, since):
            writer.writerow((sample.timestamp.isoformat(), plug_id, sample.power_watts))
            if buffer.tell() >= 8192:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
        if buffer.tell():
            yield buffer.getvalue()
