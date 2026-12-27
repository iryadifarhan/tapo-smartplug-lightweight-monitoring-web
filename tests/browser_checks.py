"""Run the dashboard browser checks against the Go test server."""

import sys

from playwright.sync_api import Error, expect, sync_playwright


def test_browser_matches_api_and_displays_control_feedback(page):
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


def test_dashboard_remains_operable_on_a_narrow_touch_screen(page):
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


def main():
    url, name = sys.argv[1:]
    checks = {
        "test_browser_matches_api_and_displays_control_feedback":
            test_browser_matches_api_and_displays_control_feedback,
        "test_dashboard_remains_operable_on_a_narrow_touch_screen":
            test_dashboard_remains_operable_on_a_narrow_touch_screen,
    }
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Error:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
        with browser:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(4000)
            page.goto(url)
            checks[name](page)


if __name__ == "__main__":
    main()
