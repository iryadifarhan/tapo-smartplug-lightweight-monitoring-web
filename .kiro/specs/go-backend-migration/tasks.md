# Tapo Monitor Go Migration — Implementation Tasks

Complete one numbered task at a time. Record its verification before marking it `[x]`. All tasks start unchecked. Armbian checks and production cutover require the operator's involvement.

- [x] **1. Capture Python compatibility fixtures.** _R2, R3._
  - Record sanitized API and WebSocket fixtures, representative YAML, CSV, tariff and SQLite files, and valid and invalid `.xls` cases.
  - Cover zero and unavailable readings, stale and offline devices, reload failures, auth and origin checks, and estimates with partial or imported coverage.
  - Verified by running `scripts/capture-go-fixtures.py` against FastAPI with simulated plugs and generated NAS data. Captured responses and files are in `tests/fixtures/go-migration/`.

- [x] **2. Implement and verify the Go device adapter off-host.** _R1, R5._
  - Reuse the adapter from the read-only probe implementation where applicable. Verify separate polling loops, supported telemetry and units, fresh timestamps, 403 reauthentication and one retry, timeout and backoff, and reconnect recovery with a simulated device.
  - Verify that one unavailable plug does not prevent the others from polling and that an uncertain relay write is followed by device readback.
  - Verified off-host with `go test ./internal/plug` using scripted sessions and simulated plugs. Live P115 compatibility remains a cutover check.

- [x] **3. Port persistence, energy calculations, and import.** _R3._
  - Run the same inputs through Python and Go. On copied data, verify that Go reads Python writes and Python reads Go writes.
  - Verify restart persistence, an import dry run without writes, repeat-import idempotency, and recovery after failed writes.
  - Verified with `go test ./internal/energy`, including Python readback of Go-written CSV, tariff JSON, and SQLite data in a scratch directory.

- [x] **4. Port the server and embed the dashboard.** _R2._
  - Run HTTP, WebSocket, and browser parity checks. Use a fake device to exercise command failures, timeouts, schedule execution, and webhook delivery before testing a physical relay.
  - Verified off-host with `go test . ./internal/...`, including captured Python API and WebSocket response comparisons, simulated scheduling and webhook delivery, and the existing desktop and narrow-screen dashboard checks against the Go server.

- [x] **5. Build and qualify the ARM64 release off-host.** _R4, R5._
  - Build, test, and publish the ARM64 image in CI. Record the digest, the complete image's DISK USAGE and CONTENT SIZE, and the measured space needed to pull and unpack it. Keep the Python release path available.
  - Rehearse switching back to Python after Go has written to copied NAS data. Record the rollback commands and the checks that determine whether the current data can be retained.
  - [ARM64 CI run 51981121677](https://github.com/iryadifarhan/tapo-smartplug-lightweight-monitoring-web/actions/runs/51981121677) passed the browser, API, storage readback, deployment rollback, image smoke, and clean-runner pull checks. Candidate digest `sha256:45cd5942ef4a7756b58462379cd68c25ce9833d03a28c19e792f6fb30cf89f7d`. Docker reported **18.2 MB DISK USAGE** and **5.36 MB CONTENT SIZE**. The clean runner used **18,432,000 bytes** of additional filesystem space after pull and unpack. This measurement excludes transient peak allocation and must be rechecked against the Armbian host's storage layout before pulling.

- [x] **6. Replace Python with Go and verify in the maintenance window.** _R4, R5 with the operator-approved relay-test waiver below._
  - Check root and Docker storage headroom and the NAS mount. Confirm the current Python digest is installed for rollback. Pull only the prebuilt Go digest. Verify the Go image's DISK USAGE and CONTENT SIZE with `docker image ls --tree` on Armbian and recheck remaining space before stopping Python.
  - With operator approval, stop Python, back up its data to the NAS, and recreate the same service using the Go digest with `--no-build`. Verify fresh live readings across repeated polls for each plug, dashboard access, and continuing history writes when enabled.
  - Record memory use, restarts, and OOM status. Apply the rollback criteria if triggered. Retain the Python digest and backup.
  - The production service switched to the qualified Go digest. Verified the dashboard, successive P115 readings, and new NAS history records. Armbian reported **18.2 MB DISK USAGE**, **5.36 MB CONTENT SIZE**, and **3.113 MiB** container memory at the verification sample, with zero restarts and no OOM kill.
  - The operator waived the R5 live relay test for this deployment. `pluh` is the only configured plug and supplies power to Armbian. The OFF attempt interrupted Armbian before a fresh device poll could verify either transition. After the operator restored power, verified that the NAS remounted, the Go monitor restarted, `pluh` reported ON, and new telemetry and NAS history records resumed. The physical relay test was skipped for acceptance. Keep `pluh` out of future relay tests while it supplies Armbian.

## Feasibility baseline

The initial read-only test on one P115 established that Go could read live telemetry and that the ARM64 probe image used **9.07 MB DISK USAGE** and **2.64 MB CONTENT SIZE**. Both libraries read successfully immediately after login. The primary library returned HTTP 403 on delayed reads in the initial reuse test. The complete app's size, sustained polling, and session recovery are covered by the tasks above.
