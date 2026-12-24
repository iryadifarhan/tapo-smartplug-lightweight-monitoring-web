# Redesign Details Modal — Implementation Plan

Work on one numbered task at a time. After implementing it, rebuild on Armbian with `docker compose up --build -d` and run its acceptance checks against that build. Record the results and mark its checkbox `[x]` only when the checks pass. Use controlled fixtures or browser response overrides for states the attached plugs cannot produce, and record which observations came from the physical devices. Armbian verification is performed by the user.

- [ ] **1. Build the dialog layout, tabs, and Live view.** _Requirements 1, 2, 7.1._

  - Reuse the native dialog and status stream. Build the fixed header and tab bar over a scrolling panel. Add the relay and connection display, current measurements, freshness, and recent chart. Add the optional power availability flag while preserving the existing collector's numeric value.
  - Open the modal on a connected plug and confirm focus on Live, current W/V/A, an explicit relay state, freshness, and the recent chart. Verify the chart and card continue receiving live samples and the REST fallback works with the WebSocket disconnected. Confirm the live display distinguishes measured zero, missing readings, stale readings, and offline status.
  - Test touch and keyboard at desktop and 320 CSS px, including a short landscape viewport and long names. Confirm Left, Right, Home, and End move tab focus, Enter and Space activate, and Tab reaches panel content with visible focus. Scroll long panel content and confirm the header and tabs stay reachable. Confirm Escape and Close restore the correct **View details** focus. Remove the plug via a fixture and verify the fallback focus.

- [ ] **2. Implement the Consumption panel.** _Requirements 3, 7.1._

  - Reuse the existing estimate and tariff client and endpoints. Wire the panel's visible period controls, summary, disclosure, feedback, and bounded request queue. Remove the displayed 24-hour summary and leave the history API available.
  - Use the browser network pane to confirm no estimate call on modal open or keyboard focus alone. Enter Consumption and compare Day, Week, and Month to the selected plug's responses. Confirm a single range and 24-, 168-, and 720-hour durations, visible Week access, primary IDR and kWh, and a secondary tariff.
  - Check zero, partial, insufficient, disabled, unset tariff, busy and storage errors, and an import-backed estimate when recording is off. Confirm **Retry** recovers, imported coverage is labeled, and exact durations and exclusions appear only when the disclosure opens. Verify one utility-bill line.
  - Delay requests and switch periods rapidly, leave the tab, reopen the same plug, then switch plugs. Confirm old successes, failures, and loading cleanup never update the current view. Save a different tariff via the existing workflow and confirm a new response reprices prior recorded and imported usage. Check valid decimal-comma input, invalid input feedback, and restore the intended saved tariff after the check.

- [ ] **3. Add cached device metadata and complete the Device panel.** _Requirements 4, 7.1._

  - Populate the optional address, IP, SSID, and relay timestamp fields from configuration and the existing discovery and polling paths. Expose them in the existing status contracts. Render current, last reported, and unavailable states. Keep device calls on the existing cadence.
  - Compare the configured value and any reported IP and SSID with the known device. Include a configured hostname in a fixture and verify the IP field remains null when discovery omits it. Check missing and malformed metadata, offline status, reconnect, and a reload that replaces a device under the same ID. Confirm cache fields do not cross plugs, and opening Device adds no device discovery, Wi-Fi scan, or poll.
  - With a safe test load or controlled fixture, exercise off, on, a subsequent poll, and a new on session. Verify the duration advances with polls, resets after an off/on transition, and is unavailable on stale or disconnected status. Exercise an external or scheduled transition through the poll or command path. Where the device supplies elapsed time, restart the monitor while the relay stays on and confirm the duration follows relay telemetry instead of restarting at zero with monitor uptime.

- [ ] **4. Move the recorded-power CSV action to the header.** _Requirements 5, 7.1._

  - Add the shared icon button, scope description, availability states, and native attachment action. Keep the stats probe scoped to the active plug.
  - In each tab, verify **Export power CSV** is discoverable by keyboard and assistive technology and describes the last 24 hours and exclusion of imported usage before activation. Check the same download scope on Month with imported usage. Inspect the request and the attachment and confirm the active plug, the rolling 24-hour parameter, filename, and original three columns. Compare with the unchanged API at `hours=1` and `hours=168`, and confirm `hours=169` is rejected.
  - Verify the same export for an offline plug with recorded samples, a header-only file with enabled empty history, and a disabled control while checking or with recording off. Simulate a failed check and retry it. Switch plugs while a probe is pending and verify the old URL cannot be activated.

- [ ] **5. Add and verify the Light / Dark control.** _Requirements 6, 7.1._

  - Implement early system-theme resolution, local preference storage, shared theme tokens, and chart recoloring. Keep existing dashboard toolbar controls and dialog styles usable.
  - Use fresh browser profiles or emulated system themes to check first visits in both modes and system changes before any override. Select a mode, reload, and confirm the saved choice overrides system changes. With storage blocked, confirm the current page can still change modes.
  - In both themes, inspect the navbar, tariff form, device cards, modal tabs, feedback, log and confirmation dialogs, charts and tooltips. Verify 4.5:1 normal text, 3:1 large text, and 3:1 essential graphical and focus states. Verify charts already on screen and the detail chart on reopen use the selected palette and retain their samples.

- [ ] **6. Verify the integrated deployment on Armbian.** _Requirements 1–7._

  - Run the host checks below and confirm aarch64, a healthy service, the 128 MiB limit, and the existing NAS mounts. Open several plugs in sequence and exercise Live, the 30-day estimate, and CSV export. Record peak observed container memory under that workflow, estimate response time, and any restarts or errors. Check that unused panels cause no background estimate or device requests.
  - Run the existing manager, API, history, integration, scheduling, notification, and web-auth regression checks in an Armbian test environment with the project's development requirements. Use browser checks for tab/focus behavior, chart theming, and response ordering. With authentication configured, confirm protected REST and WebSocket flows retain the existing behavior. Exercise normal controls only with a safe test load or use the existing simulator.
  - Recreate the service and confirm the saved tariff, recorded CSV history, and existing imported kWh remain readable from the NAS. Verify the existing import dry-run workflow and an estimate from known imported buckets. Check the user-selected browser theme after reload. Record any physical telemetry the deployed firmware did not supply.

## Armbian verification commands

Run from the project directory on the Armbian host with the existing configuration and mounts.

```sh
uname -m
mountpoint /mnt/nas
docker compose config --quiet
docker compose up --build -d
docker compose ps
curl --fail http://localhost:8080/api/health
docker compose logs --tail 50 smart-plug-monitor
docker inspect --format '{{.HostConfig.Memory}}' "$(docker compose ps -q smart-plug-monitor)"
docker inspect --format '{{range .Mounts}}{{println .Source .Destination .RW}}{{end}}' "$(docker compose ps -q smart-plug-monitor)"
docker stats --no-stream "$(docker compose ps -q smart-plug-monitor)"
```

Expect `aarch64`, a memory limit of `134217728` bytes, and the existing config, data, and log mounts under `/mnt/nas/smart-plug`. Repeat the stats check during the active workload. With the project's development dependencies installed in the Armbian test environment, run `python -m pytest tests/`. Use `docker compose up --build -d --force-recreate` for the persistence check.
