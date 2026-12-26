"""Capture the Python contract using synthetic data only. Regeneration needs xlwt."""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import xlwt
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_manager import ConfigurationManager
from src.electricity_tariff import TariffStore
from src.import_energy import parse_workbook
from src.imported_energy import ImportedEnergyStore
from src.main import create_app
from tests.simulator import SimulatedNetwork, SimulatedPlug
from zoneinfo import ZoneInfo


FIXTURES = ROOT / "tests" / "fixtures" / "go-migration"
NOW = datetime(2026, 1, 2, 12, tzinfo=UTC)
SETTINGS = """smart_plugs:
  - {name: Desk, ip: desk.test}
  - {name: Spare, ip: spare.test}
polling_interval: 10
energy_history: true
"""


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def write_json(name, value):
    (FIXTURES / name).write_bytes(
        (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()
    )


def seed_storage():
    (FIXTURES / "settings.yaml").write_bytes(SETTINGS.encode())
    (FIXTURES / "power-2026-01-02.csv").write_bytes(
        (
            "2026-01-02T11:59:30+00:00,desk,360.0\r\n"
            "2026-01-02T11:59:40+00:00,desk,0.0\r\n"
            "2026-01-02T11:59:50+00:00,desk,180.0\r\n"
            "2026-01-02T11:59:50+00:00,spare,25.0\r\n"
        ).encode()
    )
    for name, cell in (("valid.xls", 0.125), ("invalid.xls", "invalid kWh")):
        workbook = xlwt.Workbook()
        sheet = workbook.add_sheet("Hari")
        sheet.write(0, 0, "2026/01/02 08:00:00 - 2026/01/02 10:00:00")
        sheet.write(0, 1, "Penggunaan Energi (kWh)")
        sheet.write(1, 0, "2026/01/02 08:00:00")
        sheet.write(1, 1, cell)
        sheet.write(2, 0, "2026/01/02 09:00:00")
        sheet.write(2, 1, 0)
        workbook.save(str(FIXTURES / name))
    sheets = parse_workbook((FIXTURES / "valid.xls").read_bytes(), ZoneInfo("UTC"))
    try:
        parse_workbook((FIXTURES / "invalid.xls").read_bytes(), ZoneInfo("UTC"))
    except ValueError as error:
        assert "expected a kWh number" in str(error)
    else:
        raise AssertionError("invalid workbook accepted")
    database = FIXTURES / "imported-energy.sqlite3"
    database.unlink(missing_ok=True)
    assert ImportedEnergyStore(database).save("desk", "UTC", sheets) == 2
    TariffStore(FIXTURES / "electricity-tariff.json").write(Decimal("1500.25"))


def normalize(value):
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if isinstance(value, dict):
        return {
            key: ("<timestamp>" if key == "last_update" else
                  0 if key == "uptime_seconds" else normalize(item))
            for key, item in value.items()
        }
    return value


def capture_contract(workdir):
    auth = ("fixture-user", "fixture-password")
    settings = workdir / "settings.yaml"
    settings.write_text(SETTINGS, encoding="utf-8")
    desk, spare = SimulatedPlug(), SimulatedPlug()
    spare.energy.voltage = spare.energy.current = spare.energy.consumption_total = None
    spare.modules.clear()
    network = SimulatedNetwork(**{"desk.test": desk, "spare.test": spare})
    configuration = ConfigurationManager(config_file=settings, env_file=workdir / ".env")

    async def idle(*_args):
        await asyncio.Future()

    environment = {
        "TAPO_USERNAME": "mock-user", "TAPO_PASSWORD": "mock-password",
        "WEB_AUTH_USERNAME": auth[0], "WEB_AUTH_PASSWORD": auth[1],
        "LOG_DIR": str(workdir / "logs"),
        "DATA_DIR": str(FIXTURES),
    }
    records = {}
    with (
        patch.dict(os.environ, environment, clear=True),
        patch("src.main.run_monitor", idle),
        patch("src.main.TariffStore", lambda: TariffStore(FIXTURES / "electricity-tariff.json")),
        patch("src.main.ImportedEnergyStore", lambda: ImportedEnergyStore(FIXTURES / "imported-energy.sqlite3")),
        patch("src.smart_plug_manager.Discover.discover_single", network.discover_single),
        patch("src.api.endpoints.datetime", FixedClock),
        patch("src.energy_history.datetime", FixedClock),
    ):
        app = create_app(configuration)
        with TestClient(app) as client:
            assert client.portal is not None
            client.portal.call(app.state.plug_manager.connect_all)

            def save(name, method, path, status, **options):
                response = client.request(method, path, **options)
                assert response.status_code == status, (name, response.text)
                headers = {
                    field: response.headers[field]
                    for field in ("www-authenticate", "content-disposition", "cache-control")
                    if field in response.headers
                }
                body = response.text if name == "recorded_csv" else response.json()
                records[name] = {"status": status, "headers": headers, "body": normalize(body)}

            save("auth_required", "GET", "/api/plugs", 401)
            save("health", "GET", "/api/health", 200)
            save("snapshot", "GET", "/api/plugs", 200, auth=auth)
            save("bad_origin", "POST", "/api/plugs/desk/control", 403, auth=auth,
                 json={"action": "on"}, headers={"Origin": "https://elsewhere.test"})
            save("bad_action", "POST", "/api/plugs/desk/control", 400, auth=auth,
                 json={"action": "toggle"})
            save("missing", "GET", "/api/plugs/missing/status", 404, auth=auth)
            save("tariff", "GET", "/api/electricity/tariff", 200, auth=auth)
            save("partial_imported", "GET", "/api/plugs/desk/electricity-estimate", 200, auth=auth)
            save("insufficient", "GET", "/api/plugs/spare/electricity-estimate", 200, auth=auth)
            save("recorded_csv", "GET", "/api/plugs/desk/energy.csv", 200, auth=auth)
            save("energy", "GET", "/api/plugs/desk/energy", 200, auth=auth)
            save("bad_hours", "GET", "/api/plugs/desk/energy?hours=169", 400, auth=auth)
            with client.websocket_connect("/ws/updates", auth=auth) as socket:
                records["ws_initial"] = [normalize(socket.receive_json()) for _ in range(2)]
                save("control", "POST", "/api/plugs/desk/control", 200, auth=auth, json={"action": "on"})
                client.portal.call(app.state.plug_manager.refresh_all)
                socket.send_text("refresh")
                records["ws_changed"] = normalize(socket.receive_json())
                assert records["ws_changed"]["power_watts"] == 42.5
                desk.online = False
                client.portal.call(app.state.plug_manager.refresh_all)
                save("stale", "GET", "/api/plugs/desk/status", 200, auth=auth)
                save("degraded", "GET", "/api/health", 200)
                settings.write_text("polling_interval: 55\n", encoding="utf-8")
                save("reload_rejected", "POST", "/api/config/reload", 400, auth=auth)
                settings.write_text("smart_plugs: [{name: Spare, ip: spare.test}]\n", encoding="utf-8")
                save("reload", "POST", "/api/config/reload", 200, auth=auth)
                socket.send_text("refresh")
                while (change := socket.receive_json()) != {"event": "configuration_changed"}:
                    assert "plug_id" in change
                records["ws_reload"] = change
                save("history_disabled", "GET", "/api/plugs/spare/energy", 404, auth=auth)
            try:
                with client.websocket_connect("/ws/updates", auth=auth, headers={"Origin": "https://elsewhere.test"}):
                    raise AssertionError("cross-origin socket accepted")
            except WebSocketDisconnect as denial:
                records["ws_bad_origin"] = denial.code
            write_json("openapi.json", client.get("/openapi.json", auth=auth).json())
    write_json("contract.json", records)


if __name__ == "__main__":
    FIXTURES.mkdir(parents=True, exist_ok=True)
    seed_storage()
    with TemporaryDirectory() as directory:
        capture_contract(Path(directory))
