import asyncio
import csv
import io
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.energy_history import EnergyHistory
from src.models import PlugStatus


def test_daily_history_survives_reopen_and_ignores_stale_readings(tmp_path):
    history = EnergyHistory(str(tmp_path))
    stamp = datetime.now(UTC) - timedelta(seconds=90)
    first = PlugStatus("desk", "Desk", True, 1000, None, None, None, stamp, True)
    second = replace(first, last_update=stamp + timedelta(seconds=10))
    third = replace(first, last_update=stamp + timedelta(seconds=60), power_watts=2000)
    history.record([first])
    history.record([first])
    history.record([second])
    history.record([replace(third, connection_ok=False)])
    history.record([third])

    reopened = EnergyHistory(str(tmp_path))
    stats = reopened.statistics("desk", 24)
    assert stats.sample_count == 3
    assert stats.average_watts == pytest.approx(4000 / 3)
    assert stats.peak_watts == 2000
    assert stats.estimated_kwh == pytest.approx(10_000 / 3_600_000)
    rows = list(csv.DictReader(io.StringIO("".join(reopened.csv_rows("desk", 24)))))
    assert [float(row["power_watts"]) for row in rows] == [1000, 1000, 2000]


def test_energy_routes_and_collector(monitor, monkeypatch, tmp_path):
    app, _, _ = monitor
    monkeypatch.setenv("ENERGY_HISTORY", "true")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    with TestClient(app) as client:

        async def wait_for_samples():
            async with asyncio.timeout(4):
                while not app.state.energy_history.statistics("desk", 24).sample_count:
                    await asyncio.sleep(0.05)

        assert client.portal is not None
        client.portal.call(wait_for_samples)
        response = client.get("/api/plugs/desk/energy")
        assert response.status_code == 200 and response.json()["sample_count"] >= 1
        export = client.get("/api/plugs/desk/energy.csv")
        assert export.status_code == 200 and export.headers["content-type"].startswith(
            "text/csv"
        )
        assert ",desk," in export.text
        assert client.get("/api/plugs/unknown/energy").status_code == 404
        assert client.get("/api/plugs/desk/energy?hours=169").status_code == 400
