"""The installation's manually entered electricity tariff."""

import json
import os
import re
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from .energy_history import DEFAULT_DATA_DIRECTORY

TARIFF_FIELD = "tariff_idr_per_kwh"
TARIFF_INPUT_ERROR = (
    "Enter a tariff greater than 0 and up to 1.000.000 Rp/kWh, "
    "with at most two decimal places."
)
DEFAULT_TARIFF_FILE = DEFAULT_DATA_DIRECTORY / "electricity-tariff.json"
_TARIFF_AMOUNT = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")
_MAX_TARIFF = Decimal("1000000.00")
_MAX_FILE_BYTES = 256


def parse_tariff(value: object) -> Decimal:
    if not isinstance(value, str) or _TARIFF_AMOUNT.fullmatch(value) is None:
        raise ValueError(TARIFF_INPUT_ERROR)
    rate = Decimal(value)
    if not 0 < rate <= _MAX_TARIFF:
        raise ValueError(TARIFF_INPUT_ERROR)
    return rate


class TariffStorageError(Exception):
    """The tariff could not be read or written."""


class TariffStore:
    def __init__(self, path: Path = DEFAULT_TARIFF_FILE) -> None:
        self.path = path
        self._write_lock = Lock()

    def read(self) -> Decimal | None:
        try:
            with self.path.open("rb") as stream:
                contents = stream.read(_MAX_FILE_BYTES + 1)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise TariffStorageError from error

        try:
            if len(contents) > _MAX_FILE_BYTES:
                raise ValueError("Tariff file is too large")
            data = json.loads(contents)
            if not isinstance(data, dict) or data.keys() != {TARIFF_FIELD}:
                raise ValueError("Invalid tariff file fields")
            return parse_tariff(data[TARIFF_FIELD])
        except ValueError as error:
            raise TariffStorageError from error

    def write(self, rate: Decimal) -> None:
        with self._write_lock:
            temporary_path = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=self.path.parent, delete=False
                ) as stream:
                    temporary_path = Path(stream.name)
                    json.dump({TARIFF_FIELD: format(rate, ".2f")}, stream)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary_path, self.path)
            except OSError as error:
                if temporary_path is not None:
                    with suppress(OSError):
                        temporary_path.unlink(missing_ok=True)
                raise TariffStorageError from error
