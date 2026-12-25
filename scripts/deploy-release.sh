#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
image=${1-}
if [ "$#" -ne 1 ] || ! printf '%s\n' "$image" | grep -Eq '^ghcr\.io/iryadifarhan/tapo-smartplug-lightweight-monitoring-web@sha256:[0-9a-f]{64}$'; then
  echo 'Provide one digest reference for the smart plug GHCR image.' >&2
  exit 2
fi

mountpoint -q /mnt/nas || { echo '/mnt/nas is not mounted.' >&2; exit 1; }
for path in /mnt/nas/smart-plug/config/settings.yaml /mnt/nas/smart-plug/data /mnt/nas/smart-plug/logs .env; do
  [ -e "$path" ] || { echo "Missing required path: $path" >&2; exit 1; }
done
exec 9>/mnt/nas/smart-plug/.deploy.lock
flock -n 9 || { echo 'Another deployment is running.' >&2; exit 1; }

container=$(APP_IMAGE_REF="$image" docker compose ps -q smart-plug-monitor)
previous=''
if [ -n "$container" ]; then
  previous=$(docker inspect --format '{{.Config.Image}}' "$container")
  docker image inspect "$previous" >/dev/null
fi

APP_IMAGE_REF="$image" docker compose pull smart-plug-monitor

rollback() {
  echo 'Update failed.' >&2
  if [ -z "$previous" ]; then
    echo 'No previous running image was found. Follow the first-cutover recovery instructions.' >&2
    return 1
  fi
  echo "Restoring previous image: $previous" >&2
  if APP_IMAGE_REF="$previous" docker compose up -d --no-build --wait --wait-timeout 120 smart-plug-monitor && \
     curl --fail --silent --show-error http://127.0.0.1:8080/api/health >/dev/null; then
    echo 'Previous image restored.' >&2
  else
    echo 'Rollback failed. Inspect the service and recover manually.' >&2
  fi
  return 1
}

if ! APP_IMAGE_REF="$image" docker compose up -d --no-build --wait --wait-timeout 120 smart-plug-monitor || \
   ! curl --fail --silent --show-error http://127.0.0.1:8080/api/health >/dev/null; then
  rollback
  exit 1
fi

if ! APP_IMAGE_REF="$image" python3 - <<'PY'
import os
from pathlib import Path
import re
import stat
import tempfile

path = Path('.env')
original = path.read_text(encoding='utf-8')
lines = original.splitlines(keepends=True)
lines = [line for line in lines if not re.match(r'^\s*(?:export\s+)?APP_IMAGE_REF\s*=', line)]
if lines and not lines[-1].endswith(('\n', '\r')):
    lines[-1] += '\n'
lines.append('APP_IMAGE_REF=' + os.environ['APP_IMAGE_REF'] + '\n')
mode = stat.S_IMODE(path.stat().st_mode)
fd, temporary = tempfile.mkstemp(prefix='.env.', dir='.')
try:
    with os.fdopen(fd, 'w', encoding='utf-8') as output:
        os.fchmod(output.fileno(), mode)
        output.writelines(lines)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
PY
then
  echo 'Could not save the new image reference.' >&2
  rollback
  exit 1
fi
echo "Deployed $image"
