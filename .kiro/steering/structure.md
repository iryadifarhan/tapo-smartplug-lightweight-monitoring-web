# Project Structure

## Application

- Root `*_go.go` files serve the HTTP API, WebSocket, scheduler, embedded dashboard, and CLI.
- `internal/plug/` manages per-plug polling, relay control, and the Tapo connection.
- `internal/energy/` reads and writes NAS history, tariffs, and imported electricity totals.
- `src/static/` contains the dashboard HTML, CSS, JavaScript, and vendored Chart.js.
- `config/` contains the default and example YAML settings.

## Build and deployment

- `Dockerfile` is the single default Go image build. `docker-compose.build.yml` adds the build to the published-image service in `docker-compose.yml`.
- `.github/workflows/ci.yml` tests Go, publishes the ARM64 candidate, and verifies the pull footprint. The release workflow promotes the verified digest.
- `scripts/deploy-release.sh` updates an existing deployment using a digest. Armbian uses the published image and NAS-backed configuration, data, and logs.

## Tests and specifications

- Go tests live alongside the packages they exercise. `tests/fixtures/go-migration/` holds captured compatibility fixtures.
- `tests/browser_checks.py` drives Playwright against a Go test server. The other Python tests exercise release and deployment tooling.
- `.kiro/specs/` contains project requirements, design, task checklists, and historical migration records.
