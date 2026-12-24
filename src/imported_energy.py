"""Persistent kWh totals by plug and source interval."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from .energy_history import DEFAULT_DATA_DIRECTORY

Granularity = Literal["hour", "day"]


@dataclass(frozen=True, slots=True)
class EnergyBucket:
    start: datetime
    end: datetime
    kwh: Decimal


class ImportedEnergyStore:
    def __init__(
        self, path: Path = DEFAULT_DATA_DIRECTORY / "imported-energy.sqlite3"
    ) -> None:
        self.path = path

    def save(
        self,
        plug_id: str,
        timezone: str,
        sheets: dict[Granularity, tuple[datetime, list[EnergyBucket]]],
    ) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            database.execute(
                "CREATE TABLE IF NOT EXISTS source_zones ("
                "plug_id TEXT PRIMARY KEY, zone TEXT NOT NULL)"
            )
            database.execute(
                "CREATE TABLE IF NOT EXISTS energy_buckets ("
                "plug_id TEXT NOT NULL, kind TEXT NOT NULL, start_utc TEXT NOT NULL, "
                "end_utc TEXT NOT NULL, kwh TEXT NOT NULL, export_end TEXT NOT NULL, "
                "PRIMARY KEY (plug_id, kind, start_utc))"
            )
            database.execute(
                "INSERT OR IGNORE INTO source_zones VALUES (?, ?)", (plug_id, timezone)
            )
            saved_zone = database.execute(
                "SELECT zone FROM source_zones WHERE plug_id = ?", (plug_id,)
            ).fetchone()[0]
            if saved_zone != timezone:
                raise ValueError(f"Plug {plug_id!r} already has imports in {saved_zone}.")

            before = database.total_changes
            for kind, (export_end, buckets) in sheets.items():
                database.executemany(
                    "INSERT INTO energy_buckets VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (plug_id, kind, start_utc) DO UPDATE SET "
                    "end_utc = excluded.end_utc, kwh = excluded.kwh, "
                    "export_end = excluded.export_end "
                    "WHERE excluded.export_end > energy_buckets.export_end",
                    (
                        (
                            plug_id,
                            kind,
                            bucket.start.isoformat(),
                            bucket.end.isoformat(),
                            str(bucket.kwh),
                            export_end.isoformat(),
                        )
                        for bucket in buckets
                    ),
                )
            return database.total_changes - before

    def for_window(
        self, plug_id: str, start: datetime, end: datetime
    ) -> list[EnergyBucket]:
        try:
            self.path.stat()
        except FileNotFoundError:
            return []

        hours = []
        days = []
        database_uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(database_uri, uri=True)) as database, database:
            database.execute("BEGIN")
            table = database.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'energy_buckets'"
            ).fetchone()
            if table is None:
                return []
            for kind, target in (("hour", hours), ("day", days)):
                rows = database.execute(
                    "SELECT start_utc, end_utc, kwh FROM energy_buckets "
                    "WHERE plug_id = ? AND kind = ? AND start_utc >= ? AND start_utc < ? "
                    "AND end_utc <= ? ORDER BY start_utc",
                    (plug_id, kind, start.isoformat(), end.isoformat(), end.isoformat()),
                )
                target.extend(
                    EnergyBucket(
                        datetime.fromisoformat(start_utc),
                        datetime.fromisoformat(end_utc),
                        Decimal(kwh),
                    )
                    for start_utc, end_utc, kwh in rows
                )
        return select_buckets(hours, days)


def select_buckets(
    hours: list[EnergyBucket], days: list[EnergyBucket]
) -> list[EnergyBucket]:
    """Use finer totals when they cover the daily bucket, without counting both."""
    selected = []
    index = 0
    for day in days:
        while index < len(hours) and hours[index].end <= day.start:
            selected.append(hours[index])
            index += 1
        start_index = index
        covered_through = day.start
        while index < len(hours) and hours[index].start < day.end:
            hour = hours[index]
            if hour.start <= covered_through:
                covered_through = max(covered_through, hour.end)
            index += 1
        if covered_through >= day.end:
            selected.extend(hours[start_index:index])
        else:
            selected.append(day)
    selected.extend(hours[index:])
    return selected
