"""Import hourly and daily kWh totals from a Penggunaan Energi XLS export."""

import argparse
import sqlite3
import struct
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import xlrd
from xlrd.compdoc import CompDocError

from .config_manager import ConfigurationError, ConfigurationManager
from .imported_energy import EnergyBucket, Granularity, ImportedEnergyStore, select_buckets
from .models import plugs_by_id

_MAX_WORKBOOK_BYTES = 1024 * 1024
_MAX_ROWS = 10_000
_DATE_TIME = "%Y/%m/%d %H:%M:%S"
_ENERGY_HEADER = "Penggunaan Energi (kWh)"
_SHEETS: tuple[tuple[str, Granularity, str, timedelta], ...] = (
    ("Hari", "hour", _DATE_TIME, timedelta(hours=1)),
    ("Bulan", "day", "%Y/%m/%d", timedelta(days=1)),
)


def _in_utc(local_time: datetime, zone: ZoneInfo) -> datetime:
    earlier = local_time.replace(tzinfo=zone, fold=0)
    later = local_time.replace(tzinfo=zone, fold=1)
    if earlier.utcoffset() != later.utcoffset():
        raise ValueError(f"Ambiguous or nonexistent export time {local_time} in {zone.key}.")
    return earlier.astimezone(UTC)


def parse_workbook(
    contents: bytes, zone: ZoneInfo
) -> dict[Granularity, tuple[datetime, list[EnergyBucket]]]:
    if len(contents) > _MAX_WORKBOOK_BYTES:
        raise ValueError("Workbook exceeds the 1 MiB import limit.")
    if not contents.startswith(bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")):
        raise ValueError("Expected a binary .xls energy export.")

    book = xlrd.open_workbook(file_contents=contents, on_demand=True)
    sheets: dict[Granularity, tuple[datetime, list[EnergyBucket]]] = {}
    try:
        for name, kind, row_format, step in _SHEETS:
            if name not in book.sheet_names():
                continue
            sheet = book.sheet_by_name(name)
            if not 1 <= sheet.nrows <= _MAX_ROWS or sheet.ncols < 2:
                raise ValueError(f"Sheet {name!r} has an unsupported size or layout.")
            if sheet.cell_value(0, 1) != _ENERGY_HEADER:
                raise ValueError(f"Sheet {name!r} must contain {_ENERGY_HEADER}.")
            try:
                start_text, end_text = sheet.cell_value(0, 0).split(" - ")
                export_start = datetime.strptime(start_text, _DATE_TIME)
                export_end = datetime.strptime(end_text, _DATE_TIME)
            except (AttributeError, ValueError):
                raise ValueError(f"Sheet {name!r} has an invalid export range.") from None
            if export_end <= export_start:
                raise ValueError(f"Sheet {name!r} has an empty export range.")

            buckets = []
            seen = set()
            for row in range(1, sheet.nrows):
                stamp = sheet.cell_value(row, 0)
                amount = sheet.cell_value(row, 1)
                if stamp == "" and amount in ("", "/"):
                    continue
                try:
                    start = datetime.strptime(stamp, row_format)
                except (TypeError, ValueError):
                    raise ValueError(f"Sheet {name!r}, row {row + 1}: invalid date.") from None
                if (
                    start in seen or start.minute or start.second
                    or not export_start <= start <= export_end
                ):
                    raise ValueError(f"Sheet {name!r}, row {row + 1}: duplicate or out-of-range interval.")
                seen.add(start)
                if amount in ("", "/"):
                    continue
                if sheet.cell_type(row, 1) != xlrd.XL_CELL_NUMBER:
                    raise ValueError(f"Sheet {name!r}, row {row + 1}: expected a kWh number.")
                kwh = Decimal(str(amount))
                if not kwh.is_finite() or kwh < 0:
                    raise ValueError(f"Sheet {name!r}, row {row + 1}: invalid kWh amount.")
                end = min(start + step, export_end)
                if end == start and kwh == 0:
                    continue
                if end <= start:
                    raise ValueError(f"Sheet {name!r}, row {row + 1}: empty interval with usage.")
                buckets.append(EnergyBucket(_in_utc(start, zone), _in_utc(end, zone), kwh))
            sheets[kind] = (_in_utc(export_end, zone), sorted(buckets, key=lambda row: row.start))
    finally:
        book.release_resources()
    if not any(buckets for _, buckets in sheets.values()):
        raise ValueError("No hourly or daily kWh totals found in Hari or Bulan.")
    return sheets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", help="Path to the .xls export, or - to read from stdin")
    parser.add_argument("--plug-id", required=True, help="Configured plug ID from /api/plugs")
    parser.add_argument("--timezone", required=True, help="Export's IANA time zone")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing to disk")
    args = parser.parse_args()

    try:
        zone = ZoneInfo(args.timezone)
        settings = ConfigurationManager().load()
        if args.plug_id not in plugs_by_id(settings.smart_plugs):
            raise ValueError(f"Unknown plug ID {args.plug_id!r}. See /api/plugs.")
        if args.workbook == "-":
            contents = sys.stdin.buffer.read(_MAX_WORKBOOK_BYTES + 1)
        else:
            with Path(args.workbook).open("rb") as workbook:
                contents = workbook.read(_MAX_WORKBOOK_BYTES + 1)
        sheets = parse_workbook(contents, zone)
        hours = sheets["hour"][1] if "hour" in sheets else []
        days = sheets["day"][1] if "day" in sheets else []
        selected = select_buckets(hours, days)
        total = sum(bucket.kwh for bucket in selected)
        print(f"Plug {args.plug_id!r}, export time zone {zone.key}")
        print(f"Read {len(hours)} hourly and {len(days)} daily totals.")
        print(f"Workbook covers {selected[0].start} to {selected[-1].end} (UTC).")
        print(f"Workbook total after resolving sheet overlap: {total:f} kWh.")
        if args.dry_run:
            print("Dry run. No energy totals written.")
        else:
            changed = ImportedEnergyStore().save(args.plug_id, zone.key, sheets)
            print(f"Saved {changed} new or updated totals on the data volume.")
    except ZoneInfoNotFoundError:
        parser.exit(1, "Import failed: provide a valid IANA time zone.\n")
    except (
        ConfigurationError,
        OSError,
        ValueError,
        sqlite3.Error,
        xlrd.XLRDError,
        CompDocError,
        struct.error,
        IndexError,
    ) as error:
        parser.exit(1, f"Import failed: {error}\n")


if __name__ == "__main__":
    main()
