import os
from pathlib import Path
import subprocess

import pytest


pytestmark = pytest.mark.skipif(os.name != "posix", reason="Deployment uses POSIX shell")
PACKAGE = "ghcr.io/iryadifarhan/tapo-smartplug-lightweight-monitoring-web"
NEW_IMAGE = f"{PACKAGE}@sha256:{'a' * 64}"
OLD_IMAGE = f"{PACKAGE}@sha256:{'b' * 64}"


@pytest.fixture
def deployment(tmp_path):
    root = tmp_path / "project"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    nas = tmp_path / "nas"
    for name in ("config", "data", "logs"):
        (nas / "smart-plug" / name).mkdir(parents=True)
    (nas / "smart-plug/config/settings.yaml").write_text("smart_plugs: []\n")
    (root / ".env").write_text(f"TAPO_USERNAME=test\nAPP_IMAGE_REF={OLD_IMAGE}\n")
    source = Path(__file__).resolve().parents[1] / "scripts/deploy-release.sh"
    (scripts / "deploy-release.sh").write_text(source.read_text().replace("/mnt/nas", str(nas)))

    binaries = tmp_path / "bin"
    binaries.mkdir()
    commands = {
        "mountpoint": '#!/bin/sh\n[ "${FAIL_MOUNT:-}" != 1 ]\n',
        "curl": '#!/bin/sh\nexit 0\n',
        "docker": '''#!/bin/sh
echo "$APP_IMAGE_REF|$*" >> "$COMMAND_LOG"
case "$*" in
  "compose ps -q smart-plug-monitor") echo current ;;
  "inspect --format {{.Config.Image}} current") echo "$OLD_IMAGE" ;;
  "compose pull smart-plug-monitor") [ "${FAIL_PULL:-}" != 1 ] ;;
  "compose up "*) [ "${FAIL_UPDATE:-}" != 1 ] || [ "$APP_IMAGE_REF" = "$OLD_IMAGE" ] ;;
esac
''',
    }
    for name, content in commands.items():
        path = binaries / name
        path.write_text(content)
        path.chmod(0o755)
    env = os.environ.copy()
    env.update(PATH=f"{binaries}{os.pathsep}{env['PATH']}", OLD_IMAGE=OLD_IMAGE,
               COMMAND_LOG=str(tmp_path / "commands.log"))
    return root, env, tmp_path / "commands.log"


def invoke(deployment, **extra):
    root, env, log = deployment
    return subprocess.run(["sh", "scripts/deploy-release.sh", NEW_IMAGE], cwd=root,
                          env={**env, **extra}, capture_output=True, text=True)


def test_success_updates_image_and_preserves_credentials(deployment):
    root, _, log = deployment
    result = invoke(deployment)
    assert result.returncode == 0, result.stderr
    assert (root / ".env").read_text() == f"TAPO_USERNAME=test\nAPP_IMAGE_REF={NEW_IMAGE}\n"
    assert f"{NEW_IMAGE}|compose up -d --no-build --wait --wait-timeout 120" in log.read_text()


@pytest.mark.parametrize("failure", ["FAIL_PULL", "FAIL_UPDATE", "FAIL_MOUNT"])
def test_failure_preserves_reference_and_rolls_back_when_needed(deployment, failure):
    root, _, log = deployment
    result = invoke(deployment, **{failure: "1"})
    assert result.returncode != 0
    assert (root / ".env").read_text() == f"TAPO_USERNAME=test\nAPP_IMAGE_REF={OLD_IMAGE}\n"
    calls = log.read_text() if log.exists() else ""
    if failure == "FAIL_UPDATE":
        assert f"{OLD_IMAGE}|compose up -d --no-build --wait --wait-timeout 120" in calls
        assert "Previous image restored" in result.stderr
    else:
        assert "compose up " not in calls
