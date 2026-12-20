from datetime import UTC, datetime, time
from threading import Event

import pytest
from fastapi.testclient import TestClient
from kasa import Credentials

from src.config_manager import ConfigurationError, ConfigurationManager
from src.models import Schedule, SmartPlug
from src.scheduling import PlugScheduler
from src.smart_plug_manager import SmartPlugManager
from tests.simulator import SimulatedNetwork, SimulatedPlug


@pytest.mark.asyncio
async def test_schedules_use_local_weekday_and_execute_once_per_minute(monkeypatch):
    desk = SimulatedPlug()
    network = SimulatedNetwork(desk=desk)
    monkeypatch.setattr(
        "src.smart_plug_manager.Discover.discover_single", network.discover_single
    )
    manager = SmartPlugManager(
        [SmartPlug("Desk", "desk")],
        credentials=Credentials("mock-user", "mock-password"),
    )
    runner = PlugScheduler(
        manager,
        [Schedule("desk", time(7, 30), "on", (0,)), Schedule("desk", time(18), "off")],
        "Asia/Jakarta",
    )
    try:
        await runner.run_due(datetime(2026, 1, 4, 0, 30, tzinfo=UTC))
        assert not desk.commands
        await runner.run_due(datetime(2026, 1, 5, 0, 30, tzinfo=UTC))
        await runner.run_due(datetime(2026, 1, 5, 0, 30, 40, tzinfo=UTC))
        await runner.run_due(datetime(2026, 1, 5, 11, tzinfo=UTC))
        assert desk.commands == ["on", "off"]
    finally:
        await manager.close()


def test_lifespan_runs_configured_schedules(monitor, monkeypatch):
    app, network, path = monitor
    done = Event()
    desk = network.plugs["desk.local"]
    turn_on = desk.turn_on

    async def tracked_turn_on():
        await turn_on()
        done.set()

    class FixedTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 5, 0, 30, tzinfo=UTC)

    monkeypatch.setattr(desk, "turn_on", tracked_turn_on)
    monkeypatch.setattr("src.scheduling.datetime", FixedTime)
    with path.open("a", encoding="utf-8") as settings:
        settings.write('schedules: [{plug_id: desk, at: "00:30", action: "on"}]\n')
    with TestClient(app):
        assert done.wait(2)
        assert desk.commands == ["on"]


def test_unknown_scheduled_plug_is_rejected(tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text('schedules: [{plug_id: unknown, at: "00:30", action: "on"}]\n')
    config = ConfigurationManager(config_file=path, env_file=tmp_path / ".env")
    with pytest.raises(ConfigurationError, match=r"schedules\.0\.plug_id"):
        config.load()
