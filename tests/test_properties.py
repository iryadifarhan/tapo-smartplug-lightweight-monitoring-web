import asyncio
import socket
import threading
from time import monotonic, sleep
from unittest.mock import patch

import pytest
import uvicorn
from hypothesis import given, settings
from hypothesis import strategies as st
from kasa import Credentials
from playwright.sync_api import Error, expect, sync_playwright

from src.config_manager import ConfigurationManager
from src.models import SmartPlug
from src.smart_plug_manager import SmartPlugManager
from tests.simulator import SimulatedNetwork, SimulatedPlug


@given(st.lists(st.booleans(), min_size=1, max_size=12))
@settings(max_examples=25, deadline=None)
def test_acknowledged_states_remain_consistent_despite_an_offline_plug(actions):
    async def check():
        network = SimulatedNetwork(reachable=SimulatedPlug())
        manager = SmartPlugManager(
            [SmartPlug("Reachable", "reachable"), SmartPlug("Missing", "missing")],
            credentials=Credentials("mock-user", "mock-password"),
        )
        with patch(
            "src.smart_plug_manager.Discover.discover_single", network.discover_single
        ):
            try:
                connected = await manager.connect_all()
                assert [plug.name for plug in connected] == ["Reachable"]
                for on in actions:
                    assert (
                        await manager.control_plug("reachable", "on" if on else "off")
                    ).is_on is on
                    statuses = await manager.refresh_all()
                    assert statuses["reachable"].connection_ok
                    assert statuses["reachable"].is_on is on
                    assert not statuses["missing"].connection_ok
            finally:
                await manager.close()

    asyncio.run(check())


def test_changed_yaml_only_applies_after_explicit_reload(tmp_path, monkeypatch):
    monkeypatch.delenv("WEB_PORT", raising=False)
    path = tmp_path / "settings.yaml"
    path.write_text("web_port: 8181\n", encoding="utf-8")
    config = ConfigurationManager(config_file=path, env_file=tmp_path / ".env")
    first = config.load()
    path.write_text("web_port: 8282\n", encoding="utf-8")
    assert first.web_port == 8181
    second = config.load()
    assert second.web_port == 8282 and first.web_port == 8181


@pytest.fixture
def browser_dashboard(monitor):
    app, _, _ = monitor
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(
                app, log_level="error", access_log=False, ws="websockets-sansio"
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            deadline = monotonic() + 5
            while not server.started and monotonic() < deadline:
                sleep(0.02)
            assert server.started
            with sync_playwright() as playwright:
                try:
                    browser = playwright.chromium.launch(headless=True)
                except Error:
                    try:
                        browser = playwright.chromium.launch(
                            channel="msedge", headless=True
                        )
                    except Error:
                        pytest.skip("Run python -m playwright install chromium")
                try:
                    page = browser.new_page(viewport={"width": 390, "height": 844})
                    page.set_default_timeout(4000)
                    page.goto(f"http://127.0.0.1:{listener.getsockname()[1]}/")
                    yield page
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(5)


def test_browser_matches_api_and_displays_control_feedback(browser_dashboard):
    page = browser_dashboard
    desk = page.locator('[data-plug-id="desk"]')
    expect(desk.get_by_role("heading", name="Desk")).to_be_visible()
    status = page.evaluate(
        "fetch('/api/plugs/desk/status').then(response => response.json())"
    )
    expect(desk.locator(".plug-power")).to_have_text(f'{status["power_watts"]:g} W')
    desk.get_by_role("button", name="Turn on").click()
    expect(page.get_by_role("status").first).to_have_text("Desk turned on.")
    expect(desk.locator(".state")).to_have_text("On")
    assert page.evaluate(
        "fetch('/api/plugs/desk/status').then(response => response.json())"
    )["is_on"]

    page.route(
        "**/api/plugs/desk/control",
        lambda route: route.fulfill(status=500, json={"detail": "Simulated failure"}),
    )
    desk.get_by_role("button", name="Turn off").click()
    confirmation = page.get_by_role("dialog", name="Turn off plug?")
    expect(confirmation).to_contain_text("Turn off Desk?")
    confirmation.get_by_role("button", name="Cancel").click()
    expect(desk.locator(".state")).to_have_text("On")
    desk.get_by_role("button", name="Turn off").click()
    confirmation.get_by_role("button", name="Turn off").click()
    expect(page.get_by_role("status").first).to_have_text("Simulated failure")
    expect(desk.locator(".state")).to_have_text("On")


def test_dashboard_remains_operable_on_a_narrow_touch_screen(browser_dashboard):
    page = browser_dashboard
    page.set_viewport_size({"width": 320, "height": 550})
    desk = page.locator('[data-plug-id="desk"]')
    expect(desk).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") == 320
    assert desk.get_by_role("button", name="Turn on").bounding_box()["height"] >= 44
    desk.get_by_role("button", name="View details").click()
    dialog = page.get_by_role("dialog", name="Desk")
    expect(dialog).to_be_visible()
    assert dialog.bounding_box()["height"] <= 550
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(desk.get_by_role("button", name="View details")).to_be_focused()
