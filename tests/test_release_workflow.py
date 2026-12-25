import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def release(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_SHA", "main-sha")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("RELEASE_VERSION", "v1.0.0")
    path = Path(__file__).resolve().parents[1] / ".github/scripts/release.py"
    spec = importlib.util.spec_from_file_location("release_workflow", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pull():
    return {
        "merge_commit_sha": "main-sha",
        "merged_at": "2026-01-01",
        "base": {"ref": "main", "repo": {"full_name": "owner/repo"}},
        "head": {"ref": "dev", "sha": "dev-sha", "repo": {"full_name": "owner/repo"}},
    }


@pytest.mark.parametrize("failure", ["merge", "tree", "evidence", "conflict"])
def test_release_rejects_invalid_inputs_before_publication(release, monkeypatch, failure):
    digest = "sha256:" + "1" * 64
    calls = []

    def fake_gh(*args):
        if "/pulls" in args[1]:
            return [] if failure == "merge" else [pull()]
        return {"workflow_runs": [] if failure == "evidence" else [
            {"head_sha": "dev-sha", "conclusion": "success", "id": 7, "run_attempt": 1}
        ]}

    def fake_command(*args, **kwargs):
        calls.append(args)
        if args[:3] == ("git", "rev-list", "--parents"):
            return SimpleNamespace(stdout="main-sha parent dev-sha", returncode=0)
        if args[:2] == ("git", "rev-parse"):
            tree = "different" if failure == "tree" and args[-1].startswith("main-sha") else "same"
            return SimpleNamespace(stdout=tree, returncode=0)
        if args[:3] == ("gh", "run", "download"):
            directory = Path(args[args.index("--dir") + 1])
            (directory / "candidate-evidence.json").write_text(json.dumps({
                "sha": "dev-sha", "candidate": f"{release.PACKAGE}:dev-dev-sha",
                "digest": digest, "run_id": "7", "run_attempt": "1",
            }))
            return SimpleNamespace(stdout="", returncode=0)
        raise AssertionError(f"Unexpected command before rejection: {args}")

    monkeypatch.setattr(release, "gh_json", fake_gh)
    monkeypatch.setattr(release, "command", fake_command)
    monkeypatch.setattr(release, "manifest_digest", lambda ref: (
        "sha256:" + "2" * 64 if failure == "conflict" and ref.endswith(":v1.0.0") else digest
    ))
    with pytest.raises(RuntimeError):
        release.main()
    assert not any(args[:4] == ("docker", "buildx", "imagetools", "create") for args in calls)
