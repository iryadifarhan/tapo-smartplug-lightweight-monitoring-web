# Tapo Monitor Go Migration — Design

## Executable and deployment

Use a single Go entry point that defaults to `serve`, provides an `import-energy` subcommand, and provides a `healthcheck` subcommand for the container probe. Embed the existing dashboard with `embed`. Use `net/http`, `github.com/coder/websocket`, `go.yaml.in/yaml/v3`, `modernc.org/sqlite`, and a BIFF `.xls` reader that exposes cell types, starting with `github.com/shakinm/xlsReader`. Pin the toolchain and modules.

Build for ARM64 with `CGO_ENABLED=0` in GitHub Actions. Package the binary and TLS CA bundle in a scratch image with a gzip-compressed layer. Embed IANA timezone data. Publish the ARM64 image by digest. Preserve the Compose service, port `8080`, UID/GID `10001`, read-only configuration mount, and NAS paths. Supply credentials only at runtime.

## Device adapter

Start with the existing KLAP implementation in `github.com/tess1o/tapo-go` **v0.2.0**. Give each plug its own polling worker and serialize requests to that plug. If a read returns HTTP 403, discard the session, reconnect, and retry the read once. Bound request deadlines and cap reconnect backoff at 30 seconds.

Preserve the last successful timestamp on failure. Record per-plug poll outcomes, reconnect attempts, and the last successful reading without logging credentials or session material. If a relay write has an uncertain outcome, read the current relay state before considering a second command.

Test the 403 recovery path and connection timeouts with a simulated device before release. Use the primary library for the first Go release, based on the existing live probe. If a deployed plug cannot be monitored after cutover, roll back first. Diagnose the failure off-host, and evaluate `github.com/fabiankachlock/tapo-api` **v1.4.0** if the device library is the issue. Ship one adapter implementation.

## HTTP and WebSocket compatibility

Preserve routes, methods, response fields, error status codes and bodies, control rate limits, CSV attachment behavior, and `/docs` and `/openapi.json`. Keep `/api/health` available to probes and preserve its `ok` and `degraded` response semantics.

Preserve WebSocket snapshots, changed-status messages, `configuration_changed`, same-origin checks, and disconnects when credentials change. Apply a validated configuration reload as one change. If validation fails, keep serving the previous configuration.

## Storage and import

Preserve `power-YYYY-MM-DD.csv`, `electricity-tariff.json`, and `imported-energy.sqlite3`, including serialization and SQLite keys. Keep tariff writes atomic and workbook imports transactional and idempotent.

Accept a file path or stdin in the importer, with `--plug-id`, `--timezone`, and `--dry-run`. Preserve `Hari` and `Bulan` validation and overlap rules. Dry runs must leave storage untouched. Preserve the existing 24-hour, 7-day, and 30-day estimate windows, 20-second sample-gap limit, imported coverage and overlap rules, and repricing at the saved tariff.

## Disk preflight, cutover, and rollback

Use the CI image measurements and registry layer sizes to estimate the space needed to pull and unpack the new image. On Armbian, locate Docker's data directory and the containerd content store, then check the free space on their backing filesystems and on `/` before pulling. Keep the installed Python image for immediate rollback. Store backups and any transferred archives on the mounted NAS. Defer if space is insufficient. The release procedure uses no host image build, build cache, or automatic image cleanup.

While Python is still running, record its image digest and current plug status. Pull the Go digest and check Docker's reported **DISK USAGE**, **CONTENT SIZE**, and remaining disk space before stopping Python. In the maintenance window, stop Python, take a consistent NAS backup, and recreate the same Compose service with the Go digest and `--no-build`. Do not run a second monitor.

Check fresh readings across repeated polls for every configured plug, dashboard access, and enabled history writes. HTTP 200 from `/api/health` alone does not establish device connectivity. With the operator's approval, pause schedules on the designated safe plug, test both relay states with device readback, and restore its original relay state and schedules.

Roll back if those checks fail, Go hits its memory cap, data becomes incompatible, or a reachable plug exceeds the recovery target. Stop Go before restarting Python from the installed image. If storage is intact and compatible, resume Python on the current data to preserve history written by Go. Restore the backup if storage integrity or compatibility failed.
