"""Data exchanged by the smart plug monitor components."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, time
from typing import Literal

DEFAULT_POLL_INTERVAL = 10


@dataclass(frozen=True, slots=True)
class SmartPlug:
    name: str
    ip: str
    type: str = "p115"


def plugs_by_id(plugs: Iterable[SmartPlug]) -> dict[str, SmartPlug]:
    indexed: dict[str, SmartPlug] = {}
    for plug in plugs:
        name = plug.name.casefold()
        base_id = re.sub(r"[\W_]+", "-", name).strip("-") or "plug"
        plug_id = base_id
        suffix = 2
        while plug_id in indexed:
            plug_id = f"{base_id}-{suffix}"
            suffix += 1
        indexed[plug_id] = plug
    return indexed


@dataclass(frozen=True, slots=True)
class Schedule:
    plug_id: str
    at: time
    action: Literal["on", "off"]
    weekdays: tuple[int, ...] = tuple(range(7))


@dataclass(frozen=True, slots=True)
class AppSettings:
    smart_plugs: tuple[SmartPlug, ...] = ()
    polling_interval: float = DEFAULT_POLL_INTERVAL
    web_port: int = 8080
    log_level: str = "INFO"
    log_directory: str | None = None
    schedules: tuple[Schedule, ...] = ()
    schedule_timezone: str = "UTC"
    energy_history: bool = False
    data_directory: str | None = None


@dataclass(frozen=True, slots=True)
class PlugStatus:
    plug_id: str
    name: str
    is_on: bool
    power_watts: float
    voltage: float | None
    current: float | None
    total_energy: float | None
    last_update: datetime
    connection_ok: bool
    power_available: bool | None = None
    configured_address: str | None = None
    reported_ip: str | None = None
    wifi_ssid: str | None = None
    relay_on_since: datetime | None = None


@dataclass(frozen=True, slots=True)
class ControlResult:
    plug_id: str
    action: Literal["on", "off"]
    is_on: bool
