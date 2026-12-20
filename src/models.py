"""Data exchanged by the smart plug monitor components."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

DEFAULT_POLL_INTERVAL = 10


@dataclass(frozen=True, slots=True)
class SmartPlug:
    name: str
    ip: str
    type: str = "p115"


@dataclass(frozen=True, slots=True)
class AppSettings:
    smart_plugs: tuple[SmartPlug, ...] = ()
    polling_interval: float = DEFAULT_POLL_INTERVAL
    web_port: int = 8080
    log_level: str = "INFO"
    log_directory: str | None = None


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


@dataclass(frozen=True, slots=True)
class ControlResult:
    plug_id: str
    action: Literal["on", "off"]
    is_on: bool
