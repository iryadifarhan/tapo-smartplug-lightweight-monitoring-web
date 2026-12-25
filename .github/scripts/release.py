import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


REPO = os.environ["GITHUB_REPOSITORY"]
PACKAGE = "ghcr.io/iryadifarhan/tapo-smartplug-lightweight-monitoring-web"
VERSION = os.environ["RELEASE_VERSION"]
MAIN_SHA = os.environ["GITHUB_SHA"]


def command(*args, check=True):
    return subprocess.run(args, text=True, capture_output=True, check=check)


def gh_json(*args):
    return json.loads(command("gh", *args).stdout)


def manifest_digest(reference):
    result = command("docker", "buildx", "imagetools", "inspect", reference,
                     "--format", "{{json .Manifest}}", check=False)
    if result.returncode:
        if "not found" in result.stderr or "manifest unknown" in result.stderr:
            return None
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)["digest"]


def main():
    if os.environ["GITHUB_REF"] != "refs/heads/main":
        raise RuntimeError("Release must run on main")
    if not re.fullmatch(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", VERSION):
        raise RuntimeError("Version must use vX.Y.Z")

    pulls = gh_json("api", f"repos/{REPO}/commits/{MAIN_SHA}/pulls")
    matches = [pr for pr in pulls if pr.get("merge_commit_sha") == MAIN_SHA
               and pr.get("merged_at") and pr["base"]["ref"] == "main"
               and pr["head"]["ref"] == "dev"
               and pr["base"]["repo"]["full_name"] == REPO
               and pr["head"]["repo"] and pr["head"]["repo"]["full_name"] == REPO]
    if len(matches) != 1:
        raise RuntimeError("Expected one merged dev-to-main pull request")
    dev_sha = matches[0]["head"]["sha"]
    parents = command("git", "rev-list", "--parents", "-n", "1", MAIN_SHA).stdout.split()
    if len(parents) != 3 or parents[2] != dev_sha:
        raise RuntimeError("Expected a regular merge commit with the tested dev head")
    main_tree = command("git", "rev-parse", f"{MAIN_SHA}^{{tree}}").stdout.strip()
    dev_tree = command("git", "rev-parse", f"{dev_sha}^{{tree}}").stdout.strip()
    if main_tree != dev_tree:
        raise RuntimeError("Main and dev trees differ")

    runs = gh_json("api", f"repos/{REPO}/actions/workflows/ci.yml/runs?branch=dev&event=push&head_sha={dev_sha}&status=success&per_page=100")["workflow_runs"]
    runs = [run for run in runs if run["head_sha"] == dev_sha and run["conclusion"] == "success"]
    if not runs:
        raise RuntimeError("No successful dev CI run for the merge head")
    run = runs[0]
    with tempfile.TemporaryDirectory() as directory:
        command("gh", "run", "download", str(run["id"]), "--repo", REPO,
                "--name", f"candidate-evidence-{run['run_attempt']}", "--dir", directory)
        evidence = json.loads((Path(directory) / "candidate-evidence.json").read_text())
    digest = evidence["digest"]
    candidate = f"{PACKAGE}:dev-{dev_sha}"
    if (evidence["sha"] != dev_sha or evidence["candidate"] != candidate
            or evidence["run_id"] != str(run["id"])
            or evidence["run_attempt"] != str(run["run_attempt"])
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            or manifest_digest(candidate) != digest):
        raise RuntimeError("Candidate evidence does not match the registry")

    version_ref = f"{PACKAGE}:{VERSION}"
    existing_digest = manifest_digest(version_ref)
    if existing_digest and existing_digest != digest:
        raise RuntimeError("Version image tag already points to a different digest")
    tag = command("gh", "api", f"repos/{REPO}/git/ref/tags/{VERSION}", check=False)
    if tag.returncode == 0:
        obj = json.loads(tag.stdout)["object"]
        if obj["type"] != "commit" or obj["sha"] != MAIN_SHA:
            raise RuntimeError("Git tag already points to a different object")
    elif "HTTP 404" not in tag.stderr:
        raise RuntimeError(tag.stderr)
    release = command("gh", "release", "view", VERSION, "--repo", REPO, "--json", "body", check=False)
    reference = f"{PACKAGE}@{digest}"
    if release.returncode == 0:
        body = json.loads(release.stdout)["body"]
        if MAIN_SHA not in body or reference not in body:
            raise RuntimeError("Existing release does not match commit and digest")
    elif "release not found" not in release.stderr.lower():
        raise RuntimeError(release.stderr)

    if not existing_digest:
        command("docker", "buildx", "imagetools", "create", "--prefer-index=false", "-t", version_ref, reference)
    if manifest_digest(version_ref) != digest:
        raise RuntimeError("Promoted version digest differs from candidate")
    if tag.returncode:
        command("gh", "api", "--method", "POST", f"repos/{REPO}/git/refs",
                "-f", f"ref=refs/tags/{VERSION}", "-f", f"sha={MAIN_SHA}")
    if release.returncode:
        notes = (f"Dev commit: {dev_sha}\nMain commit: {MAIN_SHA}\n"
                 f"CI run: {run['html_url']}\nImage: {reference}\n")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as file:
            file.write(notes)
            notes_path = file.name
        try:
            command("gh", "release", "create", VERSION, "--repo", REPO, "--verify-tag",
                    "--title", VERSION, "--notes-file", notes_path)
        finally:
            Path(notes_path).unlink()
    print(f"Published {VERSION} from {reference}")


if __name__ == "__main__":
    main()
