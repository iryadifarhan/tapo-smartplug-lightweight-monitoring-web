# Design Document: Electricity Cost Estimation

## Existing implementation

`src/energy_history.py` records `(timestamp, plug_id, power_watts)` in headerless `power-YYYY-MM-DD.csv` files partitioned by UTC date. The collector uses connected, finite cached readings with newer timestamps than it last recorded for that plug. `EnergyHistory.statistics()` estimates kWh from the earlier reading in each adjacent pair and ignores intervals longer than `MAX_SAMPLE_GAP` (20 seconds). The live `PlugStatus.total_energy` counter is separate and is absent from the CSV. The current status code can substitute `0.0` when a connected plug has no instantaneous power measurement. Retained CSV zeros therefore cannot distinguish a measured zero from that fallback. The estimate uses those zeros as stored and the dashboard describes its source as recorded samples.

History is disabled by default. `energy_history` or `ENERGY_HISTORY` enables collection. `data_directory` or `DATA_DIR` locates the CSVs, defaulting to `/app/data` in Compose. The existing statistics and CSV endpoints accept `hours` between 1 and 168, and plug details show a 24-hour summary. `docker-compose.yml` binds `/mnt/nas/smart-plug/data` to writable `/app/data` and mounts `/app/config` read-only. The container runs as UID/GID `10001:10001`.

## Tariff storage

Use one small JSON file, `/app/data/electricity-tariff.json` in Compose, backed by `/mnt/nas/smart-plug/data/electricity-tariff.json`. Resolve the path from the application's default data directory. Keep that location independent of custom CSV directories, the history toggle, and configuration reloads. The JSON file stores `tariff_idr_per_kwh` as a canonical decimal string, such as `"1500.50"`. An absent file means unset. A present file that cannot be read or fails schema validation means storage unavailable. Keep the monitoring application available and log the failure without exposing internal paths, payloads, or credentials to dashboard users.

On startup, wire a tariff store into app state independently of the history collector. Read the small file when requested. Serialize updates within the existing single-process service. Validate before writing, write a temporary file in the same directory, flush and sync it, then atomically replace the destination. Treat replacement as the commit point and return success only after it succeeds. Clean up failed temporary writes. A concurrent reader sees either the previous complete value or the new complete value. A valid save can replace a malformed tariff file if the directory is writable. Run file operations off the async event loop.

## History retention and calculation

- Keep the existing CSV format and collector. Prune files whose UTC dates are earlier than the current UTC date minus 31 days. This retains the prior UTC day needed for a boundary lookback even when the 30-day window starts just after midnight UTC. Apply the same date cutoff to the new reading path so older files left behind before pruning cannot expand its work. Separate the retention setting from the existing `hours` validation cap of 168. Existing usable CSVs are read in place. There is no import or backfill for pruned days.
- Resolve `daily`, `weekly`, and `monthly` to 24, 168, and 720 hours. Capture one UTC `window_end` per request and subtract the chosen duration for `window_start`. Scan the UTC date files from `window_start - 20 seconds` through `window_end` for the selected plug only. The lookback allows a valid interval to overlap the left boundary. Ignore samples after `window_end`. Missing files are missing coverage. Unexpected disk or decoding errors produce a retryable history error.
- Stream the CSV rows with constant state. Reuse the CSV reader and gap rule where practical while preserving the legacy endpoints' statistical and export behavior. Ignore malformed rows and timestamps without a time zone. Track the last accepted timestamp for the selected plug separately from the previous usable reading to ignore duplicates and out-of-order rows. A newer timestamp with invalid, non-finite, or negative power advances the timestamp and clears the previous usable reading, breaking the interval chain. Rows without usable timestamps provide no timing information.
- For adjacent usable readings with `0 < elapsed_seconds <= 20`, intersect their interval with `[window_start, window_end)` and add the earlier sample's watts multiplied by the intersected seconds. Sum the duration of the same intervals for `covered_seconds`. Skip larger intervals and leave the uncovered time out of the calculation. There is no projection beyond the last sample, interpolation across long gaps, or fallback to live readings or `total_energy`.
- Divide total watt-seconds by `3_600_000` for kWh. Use decimal arithmetic for power, duration, and tariff in the cost calculation, with no display rounding before multiplication. Round the resulting IDR once to a whole rupiah using half-up rounding. Capture the tariff once per request so the applied tariff and calculated amount agree even if another user saves during a scan.
- A period is `insufficient_data` when it has no usable interval. It is `partial` when usable intervals leave any internal hole or leave more than 20 seconds uncovered at either edge. It is `available` otherwise. The short edge tolerance accounts for normal polling. Report actual covered duration in both cases. With history off, return `history_disabled` and scan no files. A newly deployed 30-day view with just seven days retained will be partial if it has usable intervals, and its cost covers those intervals only.

For example, two readings 10 seconds apart starting at 1,800 W contribute `0.005` kWh. At `1500.00` IDR/kWh that interval costs `7.5` IDR, displayed as `Rp8`. A following 45-second gap contributes no energy. Saving `3000.00` reprices the same recorded interval to `Rp15`.

## HTTP contracts

Use the existing `/api` router, same-origin dashboard requests, and optional `BasicAuthMiddleware`. Use JSON `POST` for updates so they pass through the existing authenticated POST origin check. Keep error responses compatible with the dashboard's string `detail` handler. Send `Cache-Control: no-store` on successful tariff and estimate responses.

| Method and path | Success response | Errors |
| --- | --- | --- |
| `GET /api/electricity/tariff` | `200` with `{"tariff_idr_per_kwh":null}` when unset or a canonical two-decimal string when set | `503` if the tariff store cannot be read or contains invalid data |
| `POST /api/electricity/tariff` | `200` with the newly saved tariff in the same response shape | `400` for invalid JSON or input, `503` if the tariff cannot be written |
| `GET /api/plugs/{plug_id}/electricity-estimate?period=daily` | `200` with the estimate object below. `period` defaults to `daily`. | `400` for an invalid period, `404` for an unknown plug, `503` when required storage is unavailable or the estimate scan is busy |

All three endpoints return `401` when existing Basic authentication is configured and the credentials are missing or invalid. Authenticated writes with a disallowed browser origin return `403`. Require a single JSON field `tariff_idr_per_kwh` for updates. The value is a plain decimal string with ASCII digits and optionally a `.` followed by one or two digits, 1–7 digits before the decimal point, and a valid amount in `(0, 1000000.00]`. Reject null, JSON numbers or booleans, grouping marks, exponent notation, and unknown fields. Dashboard input normalization trims outer whitespace and converts a single decimal comma to a dot before sending. Return a tariff-specific `400` detail for invalid values, such as “Enter a tariff greater than 0 and up to 1,000,000 Rp/kWh, with at most two decimal places.” Keep the application's general `400` handler for malformed JSON or request structure.

Example response for a monthly selection with limited recorded coverage:

```json
{
  "period": "monthly",
  "window_start": "2026-11-24T12:00:00Z",
  "window_end": "2026-12-24T12:00:00Z",
  "data_status": "partial",
  "covered_seconds": 432000,
  "energy_kwh": 1.2345,
  "tariff_idr_per_kwh": "1500.00",
  "estimated_cost_idr": 1852
}
```

`energy_kwh` is numeric without display rounding, `covered_seconds` is numeric and can include fractional seconds, and `estimated_cost_idr` is an integer. In `history_disabled` or `insufficient_data`, return null energy and cost, zero coverage, and the saved tariff or null. An unset tariff also gives null cost when energy is available. A failure to read the tariff or required history files returns `503` with a retryable message, such as “Saved tariff is unavailable. Try again.” The estimate endpoint uses the configured plug list to resolve the plug, so an offline plug still has access to its recorded history.

## Dashboard

- Provide a compact tariff form on the main dashboard, accessible independently of plug details. Use a labeled text input with `inputmode="decimal"`, an example such as `1500,50` without grouping marks, the saved rate or unset status, and a **Save tariff** button. Keep the saved value separate from edits until the server confirms. Prevent duplicate submissions while saving and announce field validation, save confirmation, and errors through the existing feedback conventions or an accessible status region. A failed save keeps the attempted input for retry.
- In **View details**, add an **Electricity cost estimate** section alongside the current history section. Use a labeled period selector with Daily, Weekly, and Monthly options and show the corresponding rolling duration. Display the browser-local date and time for the period bounds, recorded kWh, applied tariff, estimated cost, and coverage. Format kWh using `id-ID` number formatting with up to four decimal places and format currency with `Intl.NumberFormat('id-ID', { style: 'currency', currency: 'IDR' })`, setting fraction digits explicitly for rates (0–2) and costs (0). Append `/kWh` to the currency-formatted tariff.
- Show “Uses the current tariff for all recorded usage” by the setting and the estimate. Include “Estimate for this plug's recorded usage. Your utility issues the official bill. Taxes and fixed charges are excluded.” For partial data, show the actual covered duration against the window and explain that missing intervals are excluded. For disabled history, point to `energy_history: true` or `ENERGY_HISTORY=true`. For insufficient data, explain that more recorded readings are needed. For an unset tariff, direct the user to the tariff form while keeping any available kWh visible. Represent unavailable fields with a dash and contextual feedback.
- Load estimates when details open, when the period changes, or when explicitly refreshed. Reload after a successful tariff save if an estimate is visible, and fetch fresh data whenever details next open. Use the existing `requestJSON` helper and protect results from stale plug or period requests. Show a loading and retry state. Keep the legacy energy summary, CSV download, and WebSocket events independent of estimate requests.

## Resource budget

Keep the `128m` limit, default NAS mounts, and existing monitor service. Run scans off the event loop and serialize estimate scans within the service, with a bounded busy response (`503` and retry feedback) for excess concurrent requests. Avoid scanning on WebSocket updates or adding a polling loop. Scan power samples only within the selected window and short lookback, with constant memory as row counts grow. The NAS retains roughly four times as many daily CSVs at the same polling and plug count. Check actual disk use and response time at the deployed plug count on Armbian. The retained data and tariff file should remain available through restarts and image rebuilds.

## Imported energy history

`python -m src.import_energy` reads a binary `.xls` export with `xlrd`, a pure Python dependency loaded by the import command. It requires a configured plug ID and an explicit IANA export time zone. It accepts a file path or standard input, caps the workbook at 1 MiB, and offers `--dry-run`. Use `Hari` for hourly totals and `Bulan` for daily totals. Each interval starts at the row's local date or time and ends at the next boundary or the export cutoff, whichever comes first. Store UTC bounds and decimal kWh. Preserve numeric zero as exported and skip rows marked missing. The `Tahun` sheet overlaps these totals and is omitted.

Save imported totals to the default NAS data directory in `imported-energy.sqlite3` using Python's standard SQLite library and a transaction. Key rows by plug, granularity, and start time. A newer export cutoff can update a matching bucket. The same export leaves it unchanged. Each plug has a single source time zone to keep its interval boundaries consistent. The one-off Compose container shares the NAS mount and has its own `128m` limit. No extra service is needed.

For a requested window, read imported buckets that fit entirely inside the window. Hourly buckets take precedence when they cover the corresponding daily interval. Otherwise use the available daily total and exclude overlapping hourly buckets. Use imported kWh for those selected intervals, and integrate live power only for the portions outside them. Whole source buckets keep their recorded kWh without estimating a fraction beyond what the export captured. `imported_seconds` reports the duration contributed by imports. With live collection disabled, estimates can still use in-window imported data. The existing `history_disabled` response applies when live collection is off and no imported interval fits.
