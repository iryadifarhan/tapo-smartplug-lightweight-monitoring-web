# GitHub Actions CI/CD for the Smart Plug Monitor — Design

## Build and runtime configuration

The product and technology steering identify Docker Compose and the single Python 3.12 Dockerfile as the build and deployment tools. The current `docker-compose.yml` builds `smart-plug-monitor:local` on the host. Separate the Compose configurations so the Armbian runtime can consume a released image.

| Configuration | Behavior |
| --- | --- |
| `docker-compose.yml` | Require `APP_IMAGE_REF` for the `smart-plug-monitor` image. Keep the host's existing Compose project and service name, port, logging, restart policy, optional `.env`, and `128m` memory limit. |
| `docker-compose.build.yml` | Add the existing root build context and `Dockerfile` to the service for CI and local development. Set `APP_IMAGE_REF` explicitly to the candidate tag in CI or to `smart-plug-monitor:local` for local builds. |

Keep `/mnt/nas/smart-plug/config` read-only at `/app/config` and keep `/mnt/nas/smart-plug/data` and `/mnt/nas/smart-plug/logs` writable at `/app/data` and `/app/logs` for runtime UID/GID `10001:10001`. The image may contain the tracked empty-device `config/settings.yaml`. The production settings and `.env` containing `TAPO_USERNAME` and `TAPO_PASSWORD` stay on Armbian.

Use `ghcr.io/iryadifarhan/tapo-smartplug-lightweight-monitoring-web` as the package for both candidate and version tags. Link the package to this GitHub repository using the OCI source label and make it public on initial setup. Verify anonymous pulls after setting visibility. [GHCR visibility and authentication](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

## CI on `dev`

Use `.github/workflows/ci.yml` with a `push` trigger scoped to `dev` and the native GitHub-hosted `ubuntu-24.04-arm` runner. Check out the push SHA. Install Python 3.12, both project requirements files, and Playwright Chromium with its system dependencies. Run `python -m pytest tests/` and fail CI if the browser tests in `tests/test_properties.py` skip for an unavailable browser. [GitHub-hosted runner options](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job)

Build the candidate with `docker compose -f docker-compose.yml -f docker-compose.build.yml build smart-plug-monitor`. Inspect the result for `linux/arm64` and start that same image with the checked-in sample settings and disposable writable state. Require a successful response from `/api/health` within a bounded wait. Clean up the smoke-test resources on success or failure.

After the checks pass, publish the tested image with `GITHUB_TOKEN` and `packages: write`. Read the digest from GHCR and save a workflow artifact with the full source SHA, candidate reference, remote digest, CI run ID, and run attempt. Treat candidate tags as immutable. A retry may reuse a tag with the same digest and must report a conflict if publication would change it. A release accepts evidence only from a completed, successful run of this workflow for the exact `dev` SHA.

## Release on `main`

Configure a `main` branch ruleset to require a pull request and allow only the merge-commit method. Keep merge commits enabled in the repository. The release workflow independently verifies the PR source and merge commit. [GitHub rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets) · [GitHub merge methods](https://docs.github.com/en/pull-requests/reference/pull-request-merges)

Use `.github/workflows/release.yml` with `workflow_dispatch` and a required `version` input. Reject a ref other than `refs/heads/main` and validate `vX.Y.Z` before any writes. Use the `main` SHA at dispatch throughout the run. Serialize release runs without canceling an in-progress release or deployment.

1. Find the merged pull request whose recorded merge commit is the release SHA. Require base `main`, head `dev`, and the same repository for both. Verify the release commit has two parents and its second parent is the PR head SHA. Compare the Git trees of the release commit and that head SHA. If they differ, integrate the intended changes on `dev`, pass CI, and merge again before releasing.
2. Look up a completed successful `dev` push run of `ci.yml` for that head SHA and read the artifact for the successful run attempt. Verify its SHA and run identifiers, then resolve `dev-<full-commit-sha>` in GHCR and require the same digest. Stop if evidence is missing, expired, or inconsistent. Give the operator the failing check in the job summary.
3. Check the existing Git tag, GitHub Release, and GHCR version tag for conflicts before writing. Promote `<package>@sha256:<digest>` to `<package>:vX.Y.Z` using `docker buildx imagetools create --prefer-index=false`. Resolve the published version tag and require exact equality to the candidate digest. Create the Git tag at the verified `main` SHA and publish the GitHub Release. Record the `dev` SHA, `main` SHA, CI run link, and full pull-by-digest reference. [Docker manifest promotion](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/)
4. On retry, reuse matching objects and complete missing publication steps. Reject an existing Git tag or release for another commit or a version tag or release record for another digest. Pass the verified digest reference to deployment only after publication is complete.

Give the release job `actions: read`, `pull-requests: read`, `contents: write`, and `packages: write` for evidence lookup and publication. The first release can be dispatched once the workflow is present on the default `main` branch and the merged `dev` commit has valid CI evidence. [Manual workflow dispatch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)

## Armbian rollout and rollback

Document one host-side update procedure in `DEPLOYMENT.md` and link it from the README. Use the runtime Compose file and the same project directory for updates. The procedure receives the released package reference by digest, serializes updates on the host, checks `mountpoint /mnt/nas` and the expected config, data, and log paths, and records the image reference of the currently running container. Keep the previous image available for rollback.

Set `APP_IMAGE_REF` to the incoming digest for `docker compose pull`, then run `docker compose up -d --no-build --wait --wait-timeout 120`. Check the service health and `/api/health` before saving the new digest in the host `.env`. Update only `APP_IMAGE_REF` and preserve all other host settings. A pull failure leaves the running container in place. If recreation or health checking fails, restore the previous image when available, verify its health, and report the update as failed even if rollback succeeds. Provide the old Compose configuration and local image as the first cutover's recovery path when a prior GHCR release is unavailable. [Compose runtime flags](https://docs.docker.com/reference/cli/docker/compose/up/)

## Optional deployment over Tailscale

Add a separate GitHub-hosted job to `release.yml` after publication. Pass the repository variable `DEPLOY_ENABLED` to the publication job as an environment value and emit a boolean deployment output using a case-sensitive comparison to `true`. Run the deploy job only after successful publication with that output set to `true`. Evaluate the switch before accessing deployment configuration. Keep it unset while establishing the manual release and configuring the private route.

Use the official Tailscale GitHub Action with workload identity federation. Configure the federated client ID and audience for the repository's `production` environment and match that environment's actual GitHub OIDC subject. Restrict the environment to `main`. Grant `id-token: write` only to the deploy job. The action joins the tailnet as an ephemeral `tag:gha-deploy` node. Permit that tag to reach `tag:armbian-monitor` on TCP port 22 only and check the effective policy for broader grants. [Tailscale GitHub Action](https://tailscale.com/docs/integrations/github/github-action) · [Tailnet policy](https://tailscale.com/docs/reference/syntax/policy-file) · [GitHub OIDC claims](https://docs.github.com/en/actions/reference/security/oidc)

Use OpenSSH over the tailnet with strict host-key checking. Store the dedicated SSH private key in the `production` environment and pin the Armbian host key from a trusted source. Authorize the deployment public key only for a forced deploy command under a dedicated deployment user, with forwarding and interactive terminal access disabled. Validate the request as a single digest reference for this GHCR package before invoking the host update procedure. Report deployment or rollback errors from that job and keep the published image and release available.
