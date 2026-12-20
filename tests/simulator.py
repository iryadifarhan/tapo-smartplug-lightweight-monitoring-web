"""In-memory test double for the python-kasa discovery and device interfaces."""

from dataclasses import dataclass

from kasa import AuthenticationError, Credentials, KasaException, Module


@dataclass
class SimulatedEnergy:
    current_consumption: float = 0.0
    voltage: float | None = 230.0
    current: float | None = 0.0
    consumption_total: float | None = 0.0


class SimulatedPlug:
    def __init__(self, *, load_watts: float = 42.5) -> None:
        self.load_watts = load_watts
        self.online = True
        self.is_on = False
        self.energy = SimulatedEnergy()
        self.modules = {Module.Energy: self.energy}
        self.updates = 0
        self.disconnects = 0
        self.commands: list[str] = []

    def _require_online(self) -> None:
        if not self.online:
            raise KasaException("Simulated plug is offline")

    async def update(self) -> None:
        self._require_online()
        self.updates += 1
        self.energy.current_consumption = self.load_watts if self.is_on else 0.0
        if self.energy.voltage and self.energy.current is not None:
            self.energy.current = self.energy.current_consumption / self.energy.voltage

    async def turn_on(self) -> None:
        self._require_online()
        self.commands.append("on")
        self.is_on = True

    async def turn_off(self) -> None:
        self._require_online()
        self.commands.append("off")
        self.is_on = False

    async def disconnect(self) -> None:
        self.disconnects += 1


class SimulatedNetwork:
    def __init__(self, **plugs: SimulatedPlug) -> None:
        self.plugs = plugs
        self.attempts: list[str] = []

    async def discover_single(
        self, host: str, *, credentials: Credentials
    ) -> SimulatedPlug:
        self.attempts.append(host)
        if credentials != Credentials("mock-user", "mock-password"):
            raise AuthenticationError("Simulated authentication failed")
        plug = self.plugs.get(host)
        if plug is None or not plug.online:
            raise KasaException("Simulated plug did not respond")
        return plug
