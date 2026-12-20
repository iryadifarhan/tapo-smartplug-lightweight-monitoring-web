import pytest
from fastapi.testclient import TestClient

from src.config_manager import ConfigurationManager
from src.main import create_app
from tests.simulator import SimulatedNetwork, SimulatedPlug


@pytest.fixture
def monitor(tmp_path, monkeypatch):
    for variable in (
        "CONFIG_FILE",
        "SMART_PLUGS",
        "POLLING_INTERVAL",
        "WEB_PORT",
        "LOG_LEVEL",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("TAPO_USERNAME", "mock-user")
    monkeypatch.setenv("TAPO_PASSWORD", "mock-password")
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))

    settings_file = tmp_path / "settings.yaml"
    settings_file.write_text(
        "smart_plugs: [{name: Desk, ip: desk.local}, {name: Spare, ip: spare.local}]\n",
        encoding="utf-8",
    )
    network = SimulatedNetwork(
        **{"desk.local": SimulatedPlug(), "spare.local": SimulatedPlug()}
    )
    monkeypatch.setattr(
        "src.smart_plug_manager.Discover.discover_single", network.discover_single
    )
    configuration = ConfigurationManager(
        config_file=settings_file, env_file=tmp_path / ".env"
    )
    return create_app(configuration), network, settings_file


@pytest.fixture
def client(monitor):
    app, _, _ = monitor
    with TestClient(app) as running:
        assert running.portal is not None
        running.portal.call(app.state.plug_manager.connect_all)
        yield running
