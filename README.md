# Smart Plug Web Monitor

Monitor TP-Link Tapo P115 plugs on your local network, view live power readings, and switch devices on or off. The Python 3.12 service runs on Windows or Linux for development and targets an aarch64 Armbian STB for Docker deployment.

## Run locally

1. Install Python 3.12 and create a virtual environment.

   ```sh
   python -m venv venv
   ```

2. Install the runtime dependencies and copy the Tapo credential template.

   On Windows PowerShell:

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

   On Linux:

   ```sh
   venv/bin/python -m pip install -r requirements.txt
   cp .env.example .env
   ```

3. Fill in `TAPO_USERNAME` and `TAPO_PASSWORD` in `.env`, then list your devices in `config/settings.yaml`. See [the example settings](config/example_settings.yaml) for the expected `name`, `ip`, and `type` fields. An empty device list starts a dashboard without contacting any plug.

4. Run `.\venv\Scripts\python.exe -m src.main` on Windows or `venv/bin/python -m src.main` on Linux. Open <http://localhost:8080>.

Use **Reload configuration** to apply device list and credential changes. **Activity log** shows recent diagnostics. Device status is available at `/api/plugs`, service health at `/api/health`, and OpenAPI documentation at `/docs`.

## Test locally

Using the virtual environment's Python, install development dependencies and run the suite.

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python -m pytest -q
```

The browser test can also use an installed Microsoft Edge. The device tests use an in-memory simulator and synthetic credentials.

## Run on Armbian with Docker

Install Docker Engine and Compose v2. With the NAS mounted at `/mnt/nas`, prepare `smart-plug/config`, `smart-plug/data`, and `smart-plug/logs` under that mount. Make data and logs writable by container UID/GID `10001:10001`. Copy `config/settings.yaml` to the NAS config directory and supply your Tapo credentials in the project’s `.env`.

```sh
docker compose config --quiet
docker compose up -d --build
docker compose ps
curl --fail http://localhost:8080/api/health
```

Compose exposes port 8080, caps container memory at 128 MiB, and rotates Docker logs at three files of 10 MB each. The image uses the same Dockerfile on ARM64 and x86-64.
