# Smart Plug Web Monitor

Monitor TP-Link Tapo P115 plugs on your local network, view live power readings, and switch devices on or off. The Go service embeds the dashboard in one executable. The default Dockerfile builds it for the target architecture, and CI publishes an ARM64 image for Armbian.

## Run locally

1. Install Go 1.27.1, the version used by CI, and copy the Tapo credential template.

   On Windows PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

   On Linux:

   ```sh
   cp .env.example .env
   ```

2. Fill in `TAPO_USERNAME` and `TAPO_PASSWORD` in `.env`, then list your devices in `config/settings.yaml`. See [the example settings](config/example_settings.yaml) for the expected `name`, `ip`, and `type` fields. An empty device list starts a dashboard without contacting any plug.

3. Run `go run .` from the repository root and open <http://localhost:8080>.

Use **Reload configuration** to apply device list and credential changes. **Activity log** shows recent diagnostics. Device status is available at `/api/plugs`, service health at `/api/health`, and OpenAPI documentation at `/docs`.

## Configuration

The process environment overrides `.env`, which overrides YAML, which overrides built-in defaults. In Compose, a service’s `environment` values take priority over `env_file`.

| YAML key | Environment variable | Default |
| --- | --- | --- |
| — | `CONFIG_FILE` | `config/settings.yaml` in the project |
| `smart_plugs` | `SMART_PLUGS` | `[]`. An environment override accepts a YAML or JSON list. |
| `polling_interval` | `POLLING_INTERVAL` | `10` seconds. Use a positive value at most 10. |
| `web_port` | `WEB_PORT` | `8080`. Compose fixes the container port at 8080. |
| `log_level` | `LOG_LEVEL` | `INFO`. Supported values are `DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL`. |
| `log_directory` | `LOG_DIR` | `logs/` in the project. A directory override applies at startup. |
| — | `TAPO_USERNAME`, `TAPO_PASSWORD` | Required when at least one plug is configured. |

```yaml
smart_plugs:
  - name: Desk Lamp
    ip: tapo-desk.home.arpa
    type: p115
polling_interval: 5
web_port: 8080
log_level: INFO
```

Addresses can be IPv4 literals or IPv4-resolvable hostnames. Use the `plug_id` reported by `/api/plugs` when referring to a device by ID. Store credentials in the ignored `.env` file or inject them through the process environment. Reload applies device definitions, polling cadence, Tapo credentials, and the application log level. Restart the process after changing its listening port or log directory.

Set both `WEB_AUTH_USERNAME` and `WEB_AUTH_PASSWORD` to require the browser’s HTTP Basic sign-in for the dashboard, control API, logs, and live updates. `/api/health` remains available for probes. When accessing an authenticated deployment remotely, use HTTPS and restrict direct access to the container port.

### ON/OFF schedules

Add schedules to `settings.yaml` and reload the configuration. Use local `HH:MM` times and an IANA time zone. Weekdays run from `0` (Monday) to `6` (Sunday) and default to every day. The monitor issues commands in the scheduled minute while the process is running.

```yaml
schedule_timezone: Asia/Jakarta
schedules:
  - plug_id: desk-lamp
    at: "07:30"
    action: "on"
    weekdays: [0, 1, 2, 3, 4]
  - plug_id: desk-lamp
    at: "18:00"
    action: "off"
```

`SCHEDULE_TIMEZONE` overrides the YAML time zone. Quote `"on"` and `"off"` in YAML so they are parsed as strings.

### Energy history

Set `energy_history: true` in YAML or `ENERGY_HISTORY=true` in the environment to retain connected-device power samples in daily CSV files. `data_directory` or `DATA_DIR` changes the default `data/` directory. In Compose the default directory is the NAS data mount. Old daily files are pruned and queries cover up to seven days.

**View details** shows estimated energy, average power, and peak power over 24 hours, with a **Download CSV** link. The API provides `/api/plugs/{id}/energy` and `/api/plugs/{id}/energy.csv`; both accept an `hours` query parameter. Energy is estimated from adjacent readings; long gaps contribute no energy estimate.

### Backfill electricity cost history

Copy the `Penggunaan Energi .xls` export to the Armbian host. Get the target plug ID from `/api/plugs` and use the IANA time zone in which the export was created. The workbook has no plug ID or time-zone offset. `Asia/Jakarta` below is an example for an export made in WIB.

From the project directory on Armbian, start the released service and preview the import:

```sh
docker compose up -d --no-build
plug_id='your-plug-id'
export_timezone='Asia/Jakarta'
workbook='./Penggunaan Energi .xls'

docker compose run --rm --no-deps -T smart-plug-monitor \
  import-energy --plug-id "$plug_id" --timezone "$export_timezone" \
  --dry-run - < "$workbook"
```

Check the plug, time zone, date range, and kWh total. Run the same command without `--dry-run` to save the import. A second run with the same export reports zero new or updated totals. Open **View details** for the plug and refresh the electricity cost estimate. Imported totals use the dashboard's current tariff and show up in the rolling Daily, Weekly, or Monthly view when the full source interval fits. Older totals are stored on the NAS, with the dashboard showing up to the last 30 days.

The importer uses hourly kWh from `Hari` and daily kWh from `Bulan`. Where the hourly rows cover a daily interval, they provide the finer-grained totals. The `Tahun` sheet summarizes the same usage and is skipped. An import bucket takes precedence over overlapping live samples in the cost estimate. The original power history and its CSV export stay separate. Imported totals remain available when live recording is disabled. The database is stored at `/mnt/nas/smart-plug/data/imported-energy.sqlite3`.

### Webhook notifications

Set `WEBHOOK_URL` in `.env` or the process environment, then reload configuration. The monitor sends a JSON `POST` for observed on/off changes. The payload contains `event` (`plug_state_changed`), `plug_id`, `name`, `is_on`, and a UTC `timestamp`. Initial readings establish the baseline. Delivery is best effort, and failures appear in Activity log. Use HTTPS for destinations outside the trusted LAN.

## Test locally

Run the backend checks with Go.

```sh
go test . ./internal/...
go vet . ./internal/...
```

The browser and release-tool checks use Python as test tooling. To run them with Chromium, activate a Python virtual environment first and run these commands in a POSIX shell.

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
GO_TEST_PYTHON="$(command -v python)" go test . ./internal/... -count=1
python -m pytest -q
```

On PowerShell, set `$env:GO_TEST_PYTHON` to the virtual environment's `python.exe` path before running the Go tests. The browser checks can also use an installed Microsoft Edge. The device tests use simulated plugs and synthetic credentials.

## Run on Armbian with Docker

Install Docker Engine and Compose v2. With the NAS mounted at `/mnt/nas`, prepare `smart-plug/config`, `smart-plug/data`, and `smart-plug/logs` under that mount. Make data and logs writable by container UID/GID `10001:10001`. Copy `config/settings.yaml` to the NAS config directory and supply your Tapo credentials in the project’s `.env`.

Select a Go image digest from a successful `dev` CI run or a Go release, then follow the [Armbian deployment guide](DEPLOYMENT.md) to pull it, start the service, and verify health.

Compose exposes port 8080, caps container memory at 128 MiB, and rotates Docker logs at three files of 10 MB each. The image uses the same Dockerfile on ARM64 and x86-64.

The deployment guide includes the NAS setup, smoke checks, and rollback procedure.
