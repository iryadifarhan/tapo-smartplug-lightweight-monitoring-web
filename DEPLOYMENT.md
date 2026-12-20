# Deploy on Armbian aarch64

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

## Build, run, and verify

```sh
docker compose config --quiet
docker compose up -d --build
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

After updating the source checkout, rebuild the image and inspect the new container. The bind mounts retain the NAS settings, data, and application log files.

```sh
docker compose up -d --build
docker compose ps
curl --fail http://localhost:8080/api/health
```

Use **Reload configuration** after editing NAS settings. Recreate the container after editing the project `.env`, because Compose passes those values to the process during container creation.

```sh
docker compose up -d --force-recreate
```
