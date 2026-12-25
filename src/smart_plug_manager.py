"""Maintain asynchronous connections to the configured Tapo plugs."""

import asyncio
import logging
import inspect
import ipaddress
import math
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from time import monotonic

from kasa import Credentials, Device, Discover, KasaException, Module

from .models import (
    DEFAULT_POLL_INTERVAL,
    ControlResult,
    PlugStatus,
    SmartPlug,
    plugs_by_id,
)

logger = logging.getLogger(__name__)
DEVICE_TIMEOUT = 5
MAX_RETRY_DELAY = 60


class PlugControlError(Exception):
    """A configured plug could not complete a control command."""


@dataclass(slots=True)
class _PlugConnection:
    plug: SmartPlug
    status: PlugStatus
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    device: Device | None = None
    retry_delay: float = 0
    retry_at: float = 0

    @property
    def plug_id(self) -> str:
        return self.status.plug_id


class SmartPlugManager:
    def __init__(
        self,
        plugs: Sequence[SmartPlug],
        *,
        polling_interval: float = DEFAULT_POLL_INTERVAL,
        credentials: Credentials | None = None,
    ) -> None:
        if not 0 < polling_interval <= DEFAULT_POLL_INTERVAL:
            raise ValueError("Polling interval must be greater than 0 and at most 10")
        self._polling_interval = polling_interval
        self._closed = False
        self._status_listener: Callable[[PlugStatus], None] | None = None
        self._credentials = (
            credentials
            if credentials is not None
            else Credentials(
                os.getenv("TAPO_USERNAME", ""), os.getenv("TAPO_PASSWORD", "")
            )
        )
        self._connections: dict[str, _PlugConnection] = {}
        for plug_id, plug in plugs_by_id(plugs).items():
            status = PlugStatus(
                plug_id=plug_id,
                name=plug.name,
                is_on=False,
                power_watts=0.0,
                voltage=None,
                current=None,
                total_energy=None,
                last_update=datetime.now(UTC),
                connection_ok=False,
                configured_address=plug.ip,
            )
            self._connections[plug_id] = _PlugConnection(plug, status)

    async def connect_all(self) -> list[SmartPlug]:
        """Connect to all configured plugs and return those that responded."""
        connections = self._connections.values()
        results = await asyncio.gather(*(self._connect_one(c) for c in connections))
        return [plug for plug in results if plug is not None]

    async def _connect_one(self, connection: _PlugConnection) -> SmartPlug | None:
        async with connection.lock:
            if connection.device is None:
                await self._reconnect(connection)
            return connection.plug if connection.device is not None else None

    async def _reconnect(self, connection: _PlugConnection) -> None:
        if self._closed or monotonic() < connection.retry_at:
            return
        device = await self._open_device(connection)
        if device is None:
            self._record_failure(connection)
            return
        connection.device = device
        connection.retry_delay = connection.retry_at = 0
        self._store_status(connection, device)

    def _record_failure(self, connection: _PlugConnection) -> None:
        connection.status = replace(connection.status, connection_ok=False)
        connection.retry_delay = min(
            MAX_RETRY_DELAY, max(self._polling_interval, connection.retry_delay * 2)
        )
        connection.retry_at = monotonic() + connection.retry_delay

    def set_status_listener(self, listener: Callable[[PlugStatus], None]) -> None:
        self._status_listener = listener

    def _publish_status(self, connection: _PlugConnection, status: PlugStatus) -> None:
        previous = connection.status
        connection.status = status
        if self._status_listener and (
            previous.connection_ok != status.connection_ok
            or previous.is_on != status.is_on
        ):
            self._status_listener(status)

    def _store_status(self, connection: _PlugConnection, device: Device) -> None:
        voltage = current = total_energy = None
        energy = device.modules.get(Module.Energy)
        power = energy.current_consumption if energy is not None else None
        if energy is not None:
            try:
                voltage, current, total_energy = (
                    energy.voltage,
                    energy.current,
                    energy.consumption_total,
                )
            except KasaException as error:
                logger.warning(
                    "Energy readings unavailable for %s (%s)",
                    connection.plug_id,
                    type(error).__name__,
                )
        power_available = isinstance(power, (int, float)) and math.isfinite(power)
        now = datetime.now(UTC)
        info = getattr(device, "_info", None)
        info = info if isinstance(info, dict) else {}
        ssid = None
        if isinstance(info.get("ssid"), str) and info["ssid"].strip():
            try:
                candidate = device.ssid
                if isinstance(candidate, str) and candidate.strip() and candidate.lower() not in {"unknown", "none"}:
                    ssid = candidate
            except (AttributeError, KasaException, ValueError, TypeError):
                pass
        on_since = None
        elapsed = info.get("on_time")
        if device.is_on and isinstance(elapsed, (int, float)) and math.isfinite(elapsed) and elapsed >= 0:
            try:
                on_since = now - timedelta(seconds=elapsed)
            except (OverflowError, ValueError):
                pass
        status = replace(
            connection.status,
            is_on=device.is_on,
            power_watts=power if power_available else 0.0,
            power_available=power_available,
            voltage=voltage,
            current=current,
            total_energy=total_energy,
            last_update=now,
            wifi_ssid=ssid,
            relay_on_since=on_since,
            connection_ok=True,
        )
        self._publish_status(connection, status)

    async def get_status(self, plug_id: str) -> PlugStatus:
        """Read the cached status of a configured plug."""
        return self._connections[plug_id].status

    def list_statuses(self) -> list[PlugStatus]:
        """Read one cached snapshot for each configured plug."""
        return [connection.status for connection in self._connections.values()]

    async def refresh_all(self) -> dict[str, PlugStatus]:
        """Refresh configured plugs concurrently, respecting retry deadlines."""
        await asyncio.gather(
            *(self._refresh_one(c) for c in self._connections.values())
        )
        return {plug_id: c.status for plug_id, c in self._connections.items()}

    async def poll(self) -> None:
        """Poll each plug on its own schedule until cancelled."""
        async with asyncio.TaskGroup() as tasks:
            for connection in self._connections.values():
                tasks.create_task(self._poll_one(connection))

    async def _poll_one(self, connection: _PlugConnection) -> None:
        while True:
            started = monotonic()
            await self._refresh_one(connection)
            remaining = self._polling_interval - (monotonic() - started)
            await asyncio.sleep(max(0, remaining))

    async def _refresh_one(self, connection: _PlugConnection) -> None:
        async with connection.lock:
            device = connection.device
            if device is None:
                await self._reconnect(connection)
                return
            try:
                async with asyncio.timeout(DEVICE_TIMEOUT):
                    await device.update()
            except (KasaException, OSError) as error:
                logger.warning(
                    "Status refresh failed for %s (%s)",
                    connection.plug_id,
                    type(error).__name__,
                    extra={
                        "plug_id": connection.plug_id,
                        "error_type": type(error).__name__,
                    },
                )
                await self._mark_unavailable(connection, device)
                return
            self._store_status(connection, device)

    async def control_plug(self, plug_id: str, command: str) -> ControlResult:
        """Send an on/off command and reflect the acknowledged state in the cache."""
        if command != "on" and command != "off":
            raise ValueError("Control command must be 'on' or 'off'")

        connection = self._connections[plug_id]
        is_on = command == "on"
        async with connection.lock:
            if self._closed:
                raise PlugControlError("Smart plug is unavailable")
            if connection.device is None:
                await self._reconnect(connection)
            device = connection.device
            if device is None:
                raise PlugControlError("Smart plug is unavailable")

            logger.info(
                "Sending %s command to %s",
                command,
                plug_id,
                extra={"plug_id": plug_id, "action": command},
            )
            set_power = device.turn_on if is_on else device.turn_off
            try:
                async with asyncio.timeout(DEVICE_TIMEOUT):
                    await set_power()
            except (KasaException, OSError) as error:
                logger.warning(
                    "Control command %s failed for %s (%s)",
                    command,
                    plug_id,
                    type(error).__name__,
                    extra={
                        "plug_id": plug_id,
                        "action": command,
                        "error_type": type(error).__name__,
                    },
                )
                await self._mark_unavailable(connection, device)
                raise PlugControlError(f"Could not turn smart plug {command}") from None

            self._publish_status(connection, replace(connection.status, is_on=is_on, relay_on_since=None))
            return ControlResult(plug_id, "on" if is_on else "off", is_on)

    async def _mark_unavailable(
        self, connection: _PlugConnection, device: Device
    ) -> None:
        connection.device = None
        self._record_failure(connection)
        await self._disconnect(connection.plug_id, device)

    async def _open_device(self, connection: _PlugConnection) -> Device | None:
        if not self._credentials.username or not self._credentials.password:
            logger.warning("Missing Tapo credentials for %s", connection.plug_id)
            return None

        logger.info(
            "Connecting to %s",
            connection.plug_id,
            extra={"plug_id": connection.plug_id},
        )
        device = None
        reported_ip = None
        async def discovered_raw(response):
            nonlocal reported_ip
            try:
                value = response.get("result", {}).get("ip")
                reported_ip = str(ipaddress.ip_address(value))
            except (AttributeError, TypeError, ValueError):
                pass
        try:
            async with asyncio.timeout(DEVICE_TIMEOUT):
                kwargs = {"credentials": self._credentials}
                if "on_discovered_raw" in inspect.signature(Discover.discover_single).parameters:
                    kwargs["on_discovered_raw"] = discovered_raw
                device = await Discover.discover_single(connection.plug.ip, **kwargs)
                if device is None:
                    raise KasaException("Device did not respond to discovery")
                # Discovery selects the protocol. The update authenticates.
                await device.update()
        except (KasaException, OSError) as error:
            logger.warning(
                "Connection failed for %s (%s)",
                connection.plug_id,
                type(error).__name__,
                extra={
                    "plug_id": connection.plug_id,
                    "error_type": type(error).__name__,
                },
            )
            if device is not None:
                await self._disconnect(connection.plug_id, device)
            return None
        except asyncio.CancelledError:
            if device is not None:
                await self._disconnect(connection.plug_id, device)
            raise

        connection.status = replace(connection.status, reported_ip=reported_ip)
        logger.info(
            "Connected to %s", connection.plug_id, extra={"plug_id": connection.plug_id}
        )
        return device

    async def close(self) -> None:
        """Release the connections owned by this manager."""
        self._closed = True
        connections = self._connections.values()
        await asyncio.gather(*(self._close_one(c) for c in connections))

    async def _close_one(self, connection: _PlugConnection) -> None:
        async with connection.lock:
            device = connection.device
            connection.device = None
            connection.status = replace(connection.status, connection_ok=False)
            connection.retry_delay = connection.retry_at = 0
            if device is not None:
                await self._disconnect(connection.plug_id, device)

    async def _disconnect(self, plug_id: str, device: Device) -> None:
        try:
            async with asyncio.timeout(DEVICE_TIMEOUT):
                await device.disconnect()
        except (KasaException, OSError) as error:
            logger.warning(
                "Disconnect failed for %s (%s)",
                plug_id,
                type(error).__name__,
            )
