# Tech Stack

## Runtime and build

- Go 1.27.1 is the build toolchain. The runtime is a single statically linked Go executable, with Go's HTTP server and an embedded dashboard.
- The device adapter uses the pinned `tess1o/tapo-go` implementation of KLAP. The app uses YAML settings, JSON and CSV persistence, and SQLite for imported energy.
- The dashboard uses HTML, CSS, JavaScript, and Chart.js. WebSocket updates carry JSON snapshots.
- The multi-stage default Dockerfile builds a scratch runtime image. CI builds and publishes ARM64 by digest and verifies disk usage.
- Compose runs the service on port 8080 with a `128m` memory cap. Armbian pulls a prebuilt image. It stores persistent configuration, data, and logs under `/mnt/nas`.

## Configuration

- Defaults are overridden by YAML, then `.env`, then the process environment. Compose `environment` settings take precedence over `env_file` values.
- Supply Tapo credentials at runtime through `TAPO_USERNAME` and `TAPO_PASSWORD`. Keep credentials out of Git and image layers.

## Development

```sh
go run .
go test . ./internal/...
go vet . ./internal/...
```

Python is used by the browser and release tooling. In CI, `GO_TEST_PYTHON` enables Playwright and independent storage readback checks in the Go test suite. See the README for local setup.
