# GitHub Actions CI/CD for the Smart Plug Monitor — Tasks

Execute one numbered task at a time. Check it off after its acceptance checks pass. The operator runs the Armbian checks.

- [x] **1. Separate Compose build and runtime configuration.** Keep the existing Dockerfile and add the build override. Make the runtime service consume `APP_IMAGE_REF`. _Requirements 1.2, 3.1–3.2._

  - Resolve both Compose configurations. Verify the build override uses the root Dockerfile and the runtime configuration resolves the requested image with no build section.
  - Confirm the same service, port, `128m` memory limit, and `/mnt/nas/smart-plug/{config,data,logs}` mounts. Confirm a missing `APP_IMAGE_REF` produces a configuration error.

- [x] **2. Add ARM64 CI on `dev`.** Run the existing tests, build with Compose, check the container, and publish the verified candidate. _Requirements 1.1–1.3._

  - Push to `dev` and verify the Python and Chromium checks execute, the build reports `linux/arm64`, and the container responds at `/api/health`. Verify the same run records the source SHA, remote digest, and run identifiers and publishes an anonymously pullable candidate.
  - Exercise a failing test or failed smoke check for a fresh SHA and confirm GHCR receives no candidate for it. Confirm the CI workflow triggers only on `dev` pushes.

- [x] **3. Add versioned releases on `main`.** Configure the main branch ruleset, the manual release workflow, and digest promotion. _Requirements 2.1–2.4._

  - Merge a same-repository `dev` → `main` PR using a regular merge commit. Dispatch a version on `main`. Verify the GHCR version digest equals the candidate digest, the Git tag points to the verified merge, and the release notes contain the evidence and pull reference.
  - Verify rejection before publication for an invalid version or ref, missing or mismatched CI evidence, an unsupported merge, a different tree, or a conflicting version. Use controlled cases for merge conditions blocked by the branch ruleset.
  - Verify an exact-match retry can complete a partially published release without replacing an existing version. Verify release runs do not publish concurrently.

- [ ] **4. Verify the manual rollout on Armbian.** Document and use the host update and rollback procedure with deployment disabled. _Requirements 3.1–3.3, 4.1._

  - Publish a release with `DEPLOY_ENABLED` unset. On Armbian, update Compose, verify `/mnt/nas` is mounted, and pull and start the release anonymously with `docker compose pull` and `docker compose up -d --no-build --wait`. Confirm the running digest, aarch64 compatibility, `/api/health`, and an applied memory limit of `134217728` bytes.
  - Verify the mount paths and writable data/log directories. Confirm that tariff, recorded and imported history, and settings survive recreation. Check live status and CSV export after the update, and verify plug control where a test load is available.
  - Exercise a pull failure and confirm the running container is unaffected. Exercise an unhealthy update with a previous release available and confirm it restores the previous digest and reports the failed update. Confirm a missing NAS mount blocks recreation.

- [ ] **5. Add and verify opt-in deployment over Tailscale.** Configure the post-publication job, workload identity, private SSH path, and command restriction. _Requirements 4.1–4.3._

  - Confirm unset and `false` skip deployment and still allow GHCR publication without Tailscale settings. Enable `true` after setup. Verify the production job reaches Armbian over TCP/22 and deploys the published digest.
  - Confirm a job outside the authorized production environment cannot join with the deployment identity. Verify the runner's tailnet access is limited to the intended SSH endpoint and the SSH key rejects both interactive sessions and requests outside the approved digest format.
  - Exercise an unhealthy update. Confirm the host restores the previous digest, the deploy job reports failure, and the published GHCR image and GitHub Release remain available.
