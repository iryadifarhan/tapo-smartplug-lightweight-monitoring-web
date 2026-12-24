# Redesign Details Modal

## Goal

Give each plug three focused views. **Live** answers what the plug is doing now. **Consumption** answers how much energy it used and what that usage is estimated to cost. **Device** answers where the plug is connected and how long its relay has been on. Keep the dashboard's existing visual language and use the Tapo app's view navigation as a reference.

## Requirements

### 1. Navigate plug details

1.1 Opening **View details** shall select **Live**. Show **Live**, **Consumption**, and **Device** in that order and show one panel at a time.

1.2 On desktop and narrow screens, keep the plug name, export action, close control, and tab bar visible while the active panel scrolls. Long names, network names, and dates shall fit without horizontal page scrolling or covering controls.

1.3 Support direct touch selection and keyboard navigation. Provide visible focus and selected states, keep focus within the open modal, close on Escape, and return focus to the initiating **View details** button when it still exists. Provide a dashboard focus target if that plug was removed.

### 2. Show live readings

2.1 Show relay state, plug connection status, current power in W, voltage in V, current in A, and the recent power chart. Put reading freshness near the readings. Keep cumulative energy counters, period totals, and cost out of Live.

2.2 Distinguish unavailable and stale readings from fresh values and real zero readings. When offline, make clear that any chart samples shown are previous readings and that the current relay state is unknown. Keep the existing WebSocket and polling fallback.

### 3. Summarize consumption

3.1 Show **Est. cost** in IDR and **Energy used** in kWh as the two primary values. Show **Applied tariff** in Rp/kWh as a secondary value. Offer **Day**, **Week**, and **Month** as visible choices for the existing rolling 24-hour, 7-day, and 30-day windows. Default to Day for each opening. Show one date and time range for the selected period, using the estimate's start and end.

3.2 Use the existing per-plug estimate from recorded power and imported Tapo kWh at the current saved dashboard tariff. Keep the server's coverage, overlap, rounding, and repricing rules. Preserve valid zero values and show kWh even when the tariff is unset. Keep the existing dashboard tariff editor.

3.3 Show **Partial data** for partial coverage and **Includes imported usage** when imported usage contributes. Keep exact coverage durations, exclusions, and the effect of changing the saved tariff in a collapsed **About this estimate** disclosure. Use one short line near the result to say the utility issues the official bill.

3.4 Load the estimate on entry to Consumption, period change, explicit refresh or retry, and successful tariff save while Consumption is visible. Give concise, actionable feedback for loading, absent readings, disabled recording, unset tariff, and request failure. Reject late results and errors from superseded requests, including after leaving the tab, closing or reopening the modal, switching plugs or periods, and saving a new tariff.

### 4. Describe the device

4.1 Show the configured address as entered, the IP reported by the plug when available, and the Wi-Fi network name when available. Distinguish missing fields from cached values shown after a disconnect.

4.2 Show the duration of the current relay-on session when the plug supplies enough data. Distinguish an off relay from unavailable duration. The duration shall come from relay telemetry and be independent of monitor uptime, plug boot time, and cumulative runtime. Reuse data from normal plug discovery and polling.

### 5. Export power CSV

5.1 Put an icon beside the plug name and close control with the accessible name **Export power CSV**. Show it in every tab and scope the download to the plug whose details are open.

5.2 Retain the existing dashboard export of the last 24 hours of recorded power. Explain that scope before activation in every tab, including when a 30-day estimate or imported energy is visible. Keep the endpoint's existing 1–168 hour query range, file format, and streaming attachment. Imported kWh remains available in estimates and outside the raw-power export.

5.3 Make checking, disabled recording, and unavailable export states visible and accessible. Keep the valid empty CSV behavior when recording is enabled and the selected window contains no power samples. Permit a recorded-power download for an offline plug when history is accessible.

### 6. Switch dashboard theme

6.1 Provide a labeled **Light / Dark** toggle in the main dashboard navbar. Follow the system preference in a browser with no saved choice and remember explicit selections in that browser. The toggle shall still work for the current page when browser storage is unavailable.

6.2 Apply the active theme to the dashboard, dialogs, interactive states, focus indicators, and Chart.js charts. In both modes, meet WCAG AA contrast for text and essential control, focus, and chart indicators. Use text or another visible cue in addition to color for state changes.

### 7. Preserve deployment and existing behavior

7.1 Reuse the current HTML, CSS, JavaScript, Chart.js, FastAPI, and Python-kasa stack. Preserve device controls, scheduling, notifications, tariff storage, imported energy, history routes, and existing authentication.

7.2 Run on the existing Armbian aarch64 service with its `128m` memory limit and persistent data under `/mnt/nas`. Verify one implementation task at a time on Armbian and rebuild with `docker compose up --build -d`.
