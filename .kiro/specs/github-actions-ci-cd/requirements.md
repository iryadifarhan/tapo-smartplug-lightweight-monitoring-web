# GitHub Actions CI/CD for the Smart Plug Monitor

## Goal

Move container builds for the Smart Plug Web Monitor to GitHub Actions. The monitor uses FastAPI and Python-kasa to monitor and control Tapo P115 plugs. Its production target is an aarch64 Armbian STB with 1.87 GiB RAM. The first milestone is a public GitHub Container Registry (GHCR) release that the operator can pull on Armbian. Automatic deployment is opt-in.

## Requirements

### 1. Build and test on `dev`

1. Run CI on every push to `dev`. Use the existing Python and browser test suite and verify that the browser checks execute.
2. Build a `linux/arm64` image with Docker Compose and the existing Dockerfile. Confirm the built image starts and responds successfully at `/api/health` without a physical plug or production credentials.
3. Publish `dev-<full-commit-sha>` to public GHCR only after tests, build, and container health checks pass. Record the source SHA, registry digest, and CI run so a release can verify provenance. Keep Tapo credentials and live device configuration out of the image and CI artifacts.

### 2. Release from `main`

1. Use `dev` and `main` as the two permanent branches. Require a pull request and a regular merge commit for `dev` → `main`.
2. Let a maintainer manually dispatch a release on `main` with a version in `vX.Y.Z` format. Verify the commit came from a merged same-repository `dev` → `main` pull request, its tree matches the tested `dev` commit, and a successful CI run identifies the candidate digest.
3. Promote that exact digest to the matching GHCR version tag, verify the published digest, and create the corresponding Git tag and GitHub Release. Record the Git SHAs, CI run, and digest reference in the release notes. All test and image build steps belong to `dev` CI.
4. Serialize releases. Reject missing or inconsistent evidence and version conflicts before publishing. With valid evidence, allow a retry to complete a partial release when all existing version references agree.

### 3. Pull and run on Armbian

1. Support a manual, anonymous pull of the released digest on Armbian using Docker Compose. Require a mounted `/mnt/nas` before recreating the service.
2. Preserve the `128m` container memory limit and the existing config, data, and log mounts under `/mnt/nas/smart-plug/`. Keep Tapo credentials and device settings on the host. Preserve live monitoring and control, recorded and imported energy history, saved tariff, and CSV export through the rollout.
3. Verify the new container is healthy. Record the current image before updating and restore the previous release digest if the update fails and a previous release is available. Report update and rollback outcomes and document operator recovery for a first deployment.

### 4. Deploy over Tailscale when enabled

1. Run automatic deployment only after release publication succeeds and the repository variable `DEPLOY_ENABLED` is set to `true`. Publishing and manual pulls shall work with the variable unset or false and with no Tailscale configuration in GitHub.
2. Connect from the GitHub-hosted production deploy job through Tailscale. Use authenticated SSH restricted to the Armbian deployment operation, and pass the published digest to the same pull, health check, and rollback procedure used for manual releases.
3. Report a failed deployment separately from the completed GHCR publication. Keep the published GitHub Release and image available after a deployment failure.
