# Deploy on Armbian aarch64

## Go candidate cutover

Use this procedure only after the Go ARM64 candidate passes its CI checks and an operator approves the maintenance window. CI builds the image, records its digest and Docker size, and measures a pull on a separate runner. The Armbian host pulls the image and reuses the current Compose service.

On Armbian, run `docker info --format '{{.DockerRootDir}}'` and inspect the configured containerd storage directory. Use `df -h` on `/`, those storage paths, and `/mnt/nas`. Confirm `/mnt/nas` is mounted. Compare the space consumed by the CI pull and unpack with free space on the filesystems that will hold the image. Defer the cutover if there is insufficient space with the current Python image retained.

From the existing deployment directory, record the installed Python image reference and ID. Set `GO_IMAGE_REF` to the digest from the qualified CI run.

```sh
container=$(sudo docker compose ps -q smart-plug-monitor)
test -n "$container" || exit 1
PYTHON_IMAGE_REF=$(sudo docker inspect --format '{{.Config.Image}}' "$container")
PYTHON_IMAGE_ID=$(sudo docker inspect --format '{{.Image}}' "$container")
test "$(sudo docker image inspect --format '{{.Id}}' "$PYTHON_IMAGE_REF")" = "$PYTHON_IMAGE_ID" || exit 1
sudo docker pull "${GO_IMAGE_REF:?Set GO_IMAGE_REF to the qualified ARM64 digest}"
sudo docker image ls --tree
```

Verify the Go image uses under **80 MB DISK USAGE** and recheck disk headroom. Record the Python reference and ID with the backup. Stop Python before taking a consistent backup of `/mnt/nas/smart-plug/data` under a separate NAS backup directory, and confirm the backup completed before starting Go.

```sh
sudo docker compose stop smart-plug-monitor
# Take and verify the NAS backup before running the next command.
sudo env APP_IMAGE_REF="$GO_IMAGE_REF" docker compose up -d --pull never --no-build smart-plug-monitor
```

Check `/api/plugs` across repeated polls, dashboard access, and history writes when enabled. With operator approval, test both relay states on the designated safe plug and restore its original state and schedules. Record container memory use, restarts, and OOM status. Once accepted, persist the Go digest as `APP_IMAGE_REF` in the existing deployment environment. Keep the verified Python reference and backup available.

If verification fails, stop Go before restarting Python. Use the current data if it remains intact and Python-compatible. If it does not, preserve the failed data and restore the backup while the service is stopped.

```sh
sudo env APP_IMAGE_REF="$GO_IMAGE_REF" docker compose stop smart-plug-monitor
sudo env APP_IMAGE_REF="$PYTHON_IMAGE_REF" docker compose up -d --pull never --no-build smart-plug-monitor
```

If the Go digest had already been persisted, restore `APP_IMAGE_REF` to the Python reference. Check the dashboard and per-plug freshness after restarting.

## Existing release procedure

Use an Armbian aarch64 host with Docker Engine, Compose v2, and network access to the configured Tapo P115 devices. Run the commands from the project directory on the host.

## Prepare the NAS and credentials

Check the architecture, Docker installation, and NAS mount.

```sh
uname -m
docker version
docker compose version
mountpoint /mnt/nas
```

`uname -m` should show `aarch64`. After confirming the NAS is mounted, prepare the bind mounts. The deployment runs as UID/GID `10001:10001` and needs write access to the data and log directories.

```sh
sudo install -d -m 0755 /mnt/nas/smart-plug/config
sudo install -d -o 10001 -g 10001 -m 0750 /mnt/nas/smart-plug/data /mnt/nas/smart-plug/logs
if [ ! -e /mnt/nas/smart-plug/config/settings.yaml ]; then
  sudo install -m 0644 config/settings.yaml /mnt/nas/smart-plug/config/settings.yaml
fi
if [ ! -e .env ]; then
  (umask 077; cp .env.example .env)
fi
```

Set `TAPO_USERNAME` and `TAPO_PASSWORD` in `.env`. Edit `/mnt/nas/smart-plug/config/settings.yaml` with the plugs’ LAN IP addresses or hostnames. The monitor reads configuration from the NAS bind mount.

## Pull, run, and verify

Copy the runtime Compose file and `scripts/deploy-release.sh` from the `dev` checkout at commit `39416bf` or later to the existing project directory. The `v1.0.0` release predates the deployment script. Before the first cutover, save the previous Compose file outside that directory and retain its `smart-plug-monitor:local` image. Select the digest reference from the GitHub Release notes and run the update script from the project directory. It checks the NAS, pulls the image, waits for health, and saves `APP_IMAGE_REF` in `.env`. It restores the previous running image if recreation or the health check fails.

```sh
sh scripts/deploy-release.sh 'ghcr.io/iryadifarhan/tapo-smartplug-lightweight-monitoring-web@sha256:<release-digest>'
```

On a first cutover with no previous running image, recover with the saved Compose file and local image. Confirm the NAS is mounted, then run `docker compose --project-directory "$PWD" -f <saved-compose-file> up -d --no-build` from the original project directory. Check the service health and logs before trying the release again.

```sh
docker compose config --quiet
docker compose ps
curl --fail http://localhost:8080/api/health
curl --fail http://localhost:8080/api/plugs
docker compose logs --tail 50 smart-plug-monitor
docker inspect --format '{{.HostConfig.Memory}}' "$(docker compose ps -q smart-plug-monitor)"
```

The memory command should print `134217728`. The health endpoint reports `degraded` while any configured plug is unreachable. Once the plugs connect, open `http://<host-LAN-IP>:8080` and confirm the displayed readings. For a physical on/off check, use a test plug with a safe load. Keep port 8080 on the trusted LAN or behind a TLS-terminating proxy with access controls.

For a separate ARM64 build from an emulation-capable Docker workstation, use the same Dockerfile.

```sh
docker buildx build --platform linux/arm64 --load -t smart-plug-monitor:arm64 .
docker image inspect --format '{{.Os}}/{{.Architecture}}' smart-plug-monitor:arm64
```

## Update

Select the new digest from its GitHub Release and use the same script. The bind mounts retain the NAS settings, data, and application log files.

```sh
sh scripts/deploy-release.sh 'ghcr.io/iryadifarhan/tapo-smartplug-lightweight-monitoring-web@sha256:<release-digest>'
docker compose ps
curl --fail http://localhost:8080/api/health
```

Use **Reload configuration** after editing NAS settings. Recreate the container after editing the project `.env`, because Compose passes those values to the process during container creation.

```sh
docker compose up -d --force-recreate
```
