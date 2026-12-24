# Implementation Plan: Electricity Cost Estimation

Verify one numbered task at a time on Armbian. Record the observed results and check off the numbered task after its required checks pass. Use the existing Compose service on the host. Skip local testing and local Docker deployment. The isolated checks below use temporary files and the deployed Python runtime.

## Tasks

- [ ] **1. Implement the tariff store and API.** Add tariff validation, atomic persistence in the default data directory, app wiring, and the tariff read and update routes. Use the existing authentication, origin handling, and dashboard-compatible error format. Keep the store available without a history collector. _Requirements 1.2–1.4, 3.1, 4.1, 4.2, 4.4._

  - [x] Implement the tariff store, validation, and read and update endpoints.
  - [ ] On Armbian, rebuild and start the service. Confirm `/api/health` responds and `GET /api/electricity/tariff` returns null on a fresh store. Save a valid tariff with `POST` and compare the read response with the file under `/mnt/nas/smart-plug/data`.
  - [ ] Submit an empty string, zero, a negative rate, too many decimals, a value above the maximum, a JSON number, and malformed JSON. Confirm `400` and the same saved rate after each rejection.
  - [ ] Run the tariff fixture. Confirm `503` for a corrupt file and a failed replacement, preservation of the previous value on write failure, and recovery with a valid save.
  - [ ] If authentication is configured, confirm `401` without credentials and `403` for an authenticated update with a disallowed origin.
  - [ ] Restart the service and confirm the tariff still reads back and `/api/health` responds.

- [ ] **2. Implement retention, window calculation, and the estimate API.** Extend UTC CSV retention while keeping legacy history query bounds. Stream per-plug usage for the selected period, calculate covered time and cost, and expose the estimate and its states. Keep history errors separate from missing or insufficient data. _Requirements 2.1–2.3, 3.1–3.4, 4.2–4.4._

  - [x] Implement rolling period calculation, CSV retention, and the estimate endpoint.
  - [ ] On Armbian, run the estimate fixture. Verify the 24-, 168-, and 720-hour windows, clipping across the start, UTC boundary retention, pruning, plug isolation, duplicate and malformed readings, and gaps over 20 seconds.
  - [ ] Confirm that a 1,800 W sample followed in 10 seconds contributes `0.005` kWh and reports `8` IDR at `1500.00` or `15` IDR at `3000.00`. Check partial coverage, measured zero, absent or lone readings, and an unset tariff.
  - [ ] Exercise the disabled-history response with the fixture or a history-disabled configuration. Simulate a history storage error and confirm the endpoint returns `503`.
  - [ ] Request each period for an existing plug. Confirm `400` for an invalid period and `404` for an unknown plug. With history enabled, confirm the legacy 24-hour summary and CSV downloads still work and `hours=169` returns `400`.

- [ ] **3. Add the tariff editor and cost view to the dashboard.** Add tariff editing and feedback to the dashboard, then add a per-plug estimate section with the period selector, readings, coverage explanation, and utility-bill disclaimer. Handle loading, failures, and stale responses. _Requirements 1.1–1.4, 2.1–2.4, 3.1–3.4, 4.1–4.3._

  - [x] Implement the dashboard tariff editor, period selector, estimate display, and feedback states.
  - [ ] Open the deployed dashboard. Verify decimal-comma input, feedback for invalid input, and a successful save that survives page reload.
  - [ ] Confirm Daily is the default. Select Weekly and Monthly and compare kWh, tariff, coverage, and rounded Rp with the API responses. Change the tariff and check repricing. If new samples arrive during the comparison, use the fixed fixture from task 2 to check the arithmetic and confirm the browser shows the latest tariff.
  - [ ] Check unset, disabled, partial, insufficient, and request-error views using available states or browser response fixtures.
  - [ ] Switch periods rapidly and then open another plug. Confirm the active view keeps the right plug and period. Check live readings and the existing energy section through their normal controls.

- [ ] **4. Deploy and verify the complete feature on Armbian.** Build from the completed checkout using the host commands below and exercise the feature through the running service with its existing NAS mounts and operational settings. _Requirements 1–4._

  - [ ] Deploy on Armbian with `docker compose up --build -d`. Confirm the architecture, container status, health response, and recent logs. Check the `134217728`-byte (128 MiB) memory limit and writable mount at `/mnt/nas/smart-plug/data`.
  - [ ] With history enabled and a connected plug, wait for two readings within 20 seconds. Compare all three dashboard periods and check the Monthly coverage label. Record monthly response time and coverage limitations. Review `docker stats --no-stream`, `du -sh /mnt/nas/smart-plug/data`, and `df -h /mnt/nas`.
  - [ ] Confirm the tariff and CSV history survive `docker compose restart smart-plug-monitor` and `docker compose up --build -d --force-recreate`. Use **Reload configuration** and check the tariff again.
  - [ ] Confirm live status and CSV downloads. Where a safe test load is available, verify normal plug control. Restore the intended tariff and history settings and record any checks that could not be exercised.

- [ ] **5. Backfill cost estimates from an XLS energy export.** _Requirements 5.1–5.3._

  - [x] Implement the Armbian CLI, NAS storage, and overlap handling for cost estimates.
  - [ ] Follow the README dry run with the real `Penggunaan Energi .xls`. For the Dec 24, 2026 export, expect `168` hourly rows, `85` daily rows, and `2.228070` kWh across the workbook after removing sheet overlap.
  - [ ] Import with the correct plug ID and export time zone. Repeat the import and confirm zero changes. Try the `Daya .xls` workbook and confirm it is rejected.
  - [ ] For a period that includes the export, compare the reported `imported_seconds` and kWh with the included source rows. Check the other plug's history, policy for live overlap, and the current tariff. Confirm the legacy power CSV stays available and the imported estimate persists after restart.

## Armbian host commands

Run from the project directory on the Armbian device, using its existing Docker installation. Check the architecture and NAS mount before building. Keep the existing configuration, history, and logs in place.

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
```

For API checks, obtain a real `plug_id` from `GET /api/plugs`. For example, from the host shell:

```sh
base_url=http://localhost:8080
curl -sS -i "$base_url/api/electricity/tariff"
curl -sS -i -H 'Content-Type: application/json' \
  --data '{"tariff_idr_per_kwh":"1500.00"}' "$base_url/api/electricity/tariff"
curl -sS -i "$base_url/api/plugs/<plug_id>/electricity-estimate?period=monthly"
```

Replace the example tariff and plug ID before checking against live data. If Basic authentication is configured, add `-u "$WEB_API_USER"` to the relevant commands and let `curl` prompt for the password. The health route remains available without credentials. For a deployment where history is disabled, enable it with the existing `energy_history: true` setting or `ENERGY_HISTORY=true` for real-reading checks. Use the dashboard's **Reload configuration** after a YAML change or recreate the container after an environment change, and restore the intended deployment setting after verification.

## Isolated Armbian fixture checks

For task 1, exercise the persistence failure and recovery paths without editing the deployed tariff file:

```sh
docker compose exec -T smart-plug-monitor python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException, Response
from src.api.endpoints import TariffUpdate, get_tariff, update_tariff
from src.electricity_tariff import TariffStore

with TemporaryDirectory() as directory:
    path = Path(directory) / "electricity-tariff.json"
    store = TariffStore(path)
    assert get_tariff(store, Response()).tariff_idr_per_kwh is None
    path.write_text("{broken", encoding="utf-8")
    try:
        get_tariff(store, Response())
    except HTTPException as error:
        assert error.status_code == 503
    else:
        raise AssertionError("Corrupt tariff accepted")

    update_tariff(TariffUpdate(tariff_idr_per_kwh="1500"), store, Response())
    with patch("src.electricity_tariff.os.replace", side_effect=OSError("fixture")):
        try:
            update_tariff(TariffUpdate(tariff_idr_per_kwh="3000"), store, Response())
        except HTTPException as error:
            assert error.status_code == 503
        else:
            raise AssertionError("Failed replacement reported success")
    assert get_tariff(store, Response()).tariff_idr_per_kwh == "1500.00"
    assert list(path.parent.iterdir()) == [path]
print("Tariff fixture passed")
PY
```

For task 2, check a month boundary across UTC files, a long gap, and repricing using reproducible sample times:

```sh
docker compose exec -T smart-plug-monitor python - <<'PY'
import csv
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from src.electricity_estimate import calculate_estimate
from src.energy_history import EnergyHistory

end = datetime(2026, 12, 24, 0, 0, 5, tzinfo=UTC)
start = end - timedelta(days=30)
rate = Decimal("1500.00")

with TemporaryDirectory() as directory:
    history = EnergyHistory(directory)
    samples = [
        (start - timedelta(seconds=10), "desk", 1800),
        (start + timedelta(seconds=10), "desk", 0),
        (start + timedelta(seconds=10), "desk", 9999),
        (start + timedelta(seconds=15), "other", 9999),
        (start + timedelta(seconds=60), "desk", 20),
        (end - timedelta(seconds=30), "zero", 0),
        (end - timedelta(seconds=25), "zero", "NaN"),
        (end - timedelta(seconds=20), "zero", 0),
        (end - timedelta(seconds=10), "zero", 0),
        (end - timedelta(seconds=10), "lone", 500),
    ]
    for stamp, plug, power in samples:
        path = Path(directory) / f"power-{stamp.date()}.csv"
        with path.open("a", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerow((stamp.isoformat(), plug, power))

    old = Path(directory) / f"power-{(end - timedelta(days=32)).date()}.csv"
    old.touch()
    history._prune(end.date())
    assert not old.exists()
    assert (Path(directory) / f"power-{(start - timedelta(seconds=10)).date()}.csv").exists()

    monthly = calculate_estimate(history, "desk", "monthly", end, rate)
    assert monthly.window_start == start
    assert monthly.data_status == "partial" and monthly.covered_seconds == 10
    assert monthly.energy_kwh == 0.005 and monthly.estimated_cost_idr == 8
    repriced = calculate_estimate(history, "desk", "monthly", end, Decimal("3000.00"))
    assert repriced.energy_kwh == monthly.energy_kwh and repriced.estimated_cost_idr == 15
    unset = calculate_estimate(history, "desk", "monthly", end, None)
    assert unset.energy_kwh == monthly.energy_kwh and unset.estimated_cost_idr is None

    for period, hours in [("daily", 24), ("weekly", 168)]:
        result = calculate_estimate(history, "desk", period, end, rate)
        assert result.window_start == end - timedelta(hours=hours)
        assert result.data_status == "insufficient_data" and result.energy_kwh is None
    zero = calculate_estimate(history, "zero", "daily", end, rate)
    assert zero.covered_seconds == 10 and zero.energy_kwh == zero.estimated_cost_idr == 0
    lone = calculate_estimate(history, "lone", "daily", end, rate)
    assert lone.energy_kwh is None and lone.estimated_cost_idr is None
    disabled = calculate_estimate(None, "desk", "daily", end, rate)
    assert disabled.data_status == "history_disabled" and disabled.estimated_cost_idr is None
print("Electricity estimate fixture passed")
PY
```
