import asyncio
from unittest.mock import Mock

import pytest
from kasa import Credentials

from src.models import SmartPlug
from src.smart_plug_manager import PlugControlError, SmartPlugManager
from tests.simulator import SimulatedNetwork, SimulatedPlug

CREDENTIALS = Credentials("mock-user", "mock-password")


@pytest.mark.asyncio
async def test_discovery_is_concurrent_and_isolates_failures(monkeypatch):
    desk = SimulatedPlug()
    network = SimulatedNetwork(desk=desk)
    both_started = asyncio.Event()
    hosts = set()

    async def discover(host, *, credentials):
        hosts.add(host)
        if len(hosts) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)
        return await network.discover_single(host, credentials=credentials)

    monkeypatch.setattr("src.smart_plug_manager.Discover.discover_single", discover)
    plugs = [SmartPlug("Desk", "desk"), SmartPlug("Missing", "missing")]
    manager = SmartPlugManager(plugs, credentials=CREDENTIALS)
    try:
        assert await manager.connect_all() == [plugs[0]]
        assert hosts == {"desk", "missing"}
        assert (await manager.get_status("desk")).connection_ok
        assert not (await manager.get_status("missing")).connection_ok
    finally:
        await manager.close()
    assert desk.disconnects == 1


@pytest.mark.asyncio
async def test_refresh_preserves_last_reading_and_retries_with_backoff(monkeypatch):
    desk = SimulatedPlug()
    desk.is_on = True
    remaining = SimulatedPlug()
    network = SimulatedNetwork(desk=desk, remaining=remaining)
    monkeypatch.setattr(
        "src.smart_plug_manager.Discover.discover_single", network.discover_single
    )
    clock = Mock(return_value=100.0)
    monkeypatch.setattr("src.smart_plug_manager.monotonic", clock)
    manager = SmartPlugManager(
        [SmartPlug("Desk", "desk"), SmartPlug("Remaining", "remaining")],
        credentials=CREDENTIALS,
    )
    try:
        history = (await manager.refresh_all())["desk"]
        assert history.power_watts == 42.5
        assert history.voltage == 230.0
        desk.online = False
        status = await manager.refresh_all()
        assert status["remaining"].connection_ok
        assert not status["desk"].connection_ok
        assert status["desk"].last_update == history.last_update
        for moment, attempts in ((109, 1), (110, 2), (129, 2), (130, 3), (169, 3)):
            clock.return_value = moment
            assert not (await manager.refresh_all())["desk"].connection_ok
            assert network.attempts.count("desk") == attempts
        clock.return_value = 170
        desk.online = True
        assert (await manager.refresh_all())["desk"].connection_ok
        assert network.attempts.count("desk") == 4
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_control_results_and_failures_are_per_plug(monkeypatch):
    desk, other = SimulatedPlug(), SimulatedPlug()
    network = SimulatedNetwork(desk=desk, other=other)
    monkeypatch.setattr(
        "src.smart_plug_manager.Discover.discover_single", network.discover_single
    )
    manager = SmartPlugManager(
        [SmartPlug("Desk", "desk"), SmartPlug("Other", "other")],
        credentials=CREDENTIALS,
    )
    try:
        await manager.connect_all()
        assert (await manager.control_plug("desk", "on")).is_on
        assert not (await manager.control_plug("desk", "off")).is_on
        assert desk.commands == ["on", "off"]
        desk.online = False
        with pytest.raises(PlugControlError, match="Could not turn smart plug on"):
            await manager.control_plug("desk", "on")
        assert (await manager.control_plug("other", "on")).is_on
        assert not (await manager.get_status("desk")).connection_ok
        with pytest.raises(ValueError, match="Control command"):
            await manager.control_plug("other", "toggle")
    finally:
        await manager.close()
