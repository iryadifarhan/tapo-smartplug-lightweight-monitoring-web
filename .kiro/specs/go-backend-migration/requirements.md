# Tapo Monitor Go Migration — Requirements

## Goal

Replace the Python backend with a single Go executable on Armbian in one maintenance window. Preserve the dashboard, device behavior, and existing NAS data. The first release covers the P115 plugs in the deployment at cutover. A parallel deployment and a 24-hour observation period are not prerequisites.

## R1 — Device compatibility

- Support every deployed P115 at cutover. Other models and untested firmware are outside the first release's compatibility guarantee.
- Preserve each configured polling interval and the existing maximum of 10 seconds during normal operation. Report relay state, live power in watts, voltage in volts, current in amps, and device metadata when available.
- Distinguish stale data, missing readings, and measured zero. Use device counters only when their reporting period is known and matches the value being compared. Preserve the existing recorded and imported energy estimates.

## R2 — Application parity

- Preserve the dashboard, off confirmation, REST and WebSocket contracts, configuration reload, optional Basic Auth, schedules, webhooks, health, logs, tariff editing, energy estimates, CSV export, and `.xls` import.
- Keep plug IDs stable across the migration. Use the Python implementation and captured fixtures as the compatibility baseline.

## R3 — Data compatibility

- Read and write the existing NAS formats so Python can resume using data written by Go. Preserve configuration precedence, UTC daily power CSVs and their retention rules, tariff JSON, and the SQLite import schema.
- Run one active monitor writer and scheduler at a time. Require no production data conversion.

## R4 — Host storage and runtime limits

- Ship one statically linked `linux/arm64` executable with the dashboard and import subcommand.
- Build, test, and package the image off Armbian. On Armbian, pull only the prebuilt ARM64 release digest. Keep backups and any transferred archives under `/mnt/nas`; verify that the mount and Docker storage are on the expected filesystems.
- Before pulling, check free space on the root filesystem and the filesystems holding Docker and containerd data. Account for downloading and unpacking the Go image while retaining the existing Python rollback image. Defer the cutover if the available space is insufficient.
- On Armbian, require **under 80 MB DISK USAGE** for the complete Docker image. Run the app within the existing Compose `128m` limit without an OOM kill or restart during validation. Record **CONTENT SIZE** and peak container memory separately.

## R5 — Direct cutover and acceptance

- Before cutover, pass off-host compatibility tests and rehearse rollback with copied NAS data. Keep the running Python digest available until the Go release is accepted.
- Switch the production service to Go in a maintenance window. Within that window, verify that every configured plug reports fresh telemetry across repeated polls, that the dashboard works, and that enabled history continues writing. Verify relay control on a designated safe plug and restore its prior state.
- Test session rejection and bounded reconnect off-host with a simulated device. In production, if connectivity returns after an interruption, require a fresh reading within **60 seconds**. Apply the rollback criteria if cutover checks fail.
