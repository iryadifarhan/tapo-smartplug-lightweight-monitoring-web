#!/usr/bin/env bash
set -euo pipefail

sudo python3 - <<'PY'
import json
from pathlib import Path

path = Path("/etc/docker/daemon.json")
config = json.loads(path.read_text()) if path.exists() else {}
config.setdefault("features", {})["containerd-snapshotter"] = True
path.write_text(json.dumps(config))
PY
sudo systemctl restart docker
