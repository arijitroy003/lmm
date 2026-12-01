# Deployment specification

## Purpose and status

Read this before changing runtime packaging, environment settings, releases, or rollback.
This owns execution topology and operational checks; [user management](user-management-spec.md)
owns access rules and [persistence](persistence-provenance-spec.md) owns stored evidence.
Baseline source: `035584c57c87a7d0d651cf63f414601ab1ce9777`; staging automation added
in the accompanying change (1 December 2026). Runtime verification is recorded separately.
Checked-in configuration, a running local image, and production are separate versions.

## Inputs, outputs, and defaults

| Entry point | Checked-in behavior |
| --- | --- |
| `make run` / `make prod` | Compose build/start in background; normal service uses port 8501 |
| `make stage` | Build/start `lmm_pipeline_stage` under the `stage` profile on port 8502 |
| Successful main-push CI | Automatically deploy the tested SHA to private staging on the labelled runner |
| Native | Python 3.11+, R and required packages; `streamlit run app.py` from the checkout |
| Docker image alone | Streamlit on 7860; image health check targets 7860 |
| Compose | Overrides command and health check to container port 8501; binds host loopback |

Production service mounts `./data_store:/data` and `./logs:/app/logs`; staging uses
`data_store_stage` and `logs_stage`. Both can read optional `.env`. Compose sets
`DATA_STORE=/data`; native default is `data_store`. The repository has no `.env.example`.
Authentication inputs are `LMM_REQUIRE_AUTH`, `APP_USERNAME`, `APP_PASSWORD`, and
`USER_<NAME>_PASSWORD`; their exact seeding semantics belong to the access spec.
Keep secrets out of Git, logs, examples, and shell history.

## Implemented execution and release behavior

- Native setup: create/activate a virtualenv, run `pip install -e '.[test]'`,
  `Rscript r/install.R`, `Rscript r/install_diagnostics.R`, then Streamlit.
  System package dependencies are listed in the Dockerfile. Run from the checkout;
  relative R paths and the `db` module are not a standalone wheel deployment contract.
- Docker uses a digest-pinned `rocker/r-ver:4.6.1` base, installs R packages and
  Python dependencies, and runs as a non-root user. Bind-mount permissions must allow
  that user to write. Compose enables init, restart-unless-stopped, and HTTP health checks.
- Python requirements are ranges, and CRAN packages resolve at build time. The image
  digest and captured package/runtime provenance matter; this is not a fully locked environment.
- GitHub CI installs Python 3.11 dependencies, runs `pytest -m "not integration"`,
  and builds a Docker image without publishing it. Building is not execution of R tests.
- Only a **push to main**, after both CI jobs succeed, runs `deploy-staging` on the
  existing `self-hosted, lmm-staging` runner. This includes merged PRs and direct pushes.
  PRs and pushes to `stage` do not deploy. Job concurrency queues staging updates without
  cancelling an active deployment. Superseded main revisions skip deployment.
- Staging checks out the tested commit, then `scripts/deploy_staging.py` archives its
  source under `~/deployments/lmm-stage/releases/<sha>`. The stable Compose project is
  `lmm-stage`; only `lmm_pipeline_stage` is built/started, with `--no-deps --no-build`
  at cutover. Data, logs, and optional `.env` stay under `~/deployments/lmm-stage/`.
  Existing unmanaged port/store assignments are rejected instead of silently replaced.
- One-time migration of an existing Compose staging service requires repository variable
  `STAGING_ADOPT_EXISTING=true`. It accepts only `lmm_pipeline_stage` on 8502 with its
  own `data_store_stage`/`logs_stage` under the recorded Compose directory, rejects
  shared data mounts, waits for work, and copies stopped state into an empty managed
  store (or reuses it when already at the managed location). A consistent backup and
  the original container remain available; failure restarts
  the original container. Clear the variable after a successful migration. Normal
  deployments never adopt an arbitrary service or overwrite a nonempty destination.
- The runner user must already have Docker/Compose access and a signed-in Tailscale CLI
  with Serve permission and HTTPS available. Automation installs only the private
  `https://<host-tailnet-name>:8443` route to `http://127.0.0.1:8502`. It rejects Funnel
  on that staging port or a conflicting existing handler; production port 443 is untouched.
- Source extraction uses normal readable application permissions, separately from the
  private backup umask. A candidate-image check confirms the non-root user can read
  application files before any running staging container is stopped.
- Builds retain visible Actions logs. Before cutover, staging waits up to 30 minutes for
  queued/running analyses and figure attempts, then stops the old container and checks
  again for raced work. Unknown/locked activity fails closed. Source, a rollback image,
  and a consistent data/log/config snapshot are retained. Failed startup/health verification
  preserves failed state separately, restores the snapshot, and starts the previous image
  when available. A first deployment failure removes its failed container for a clean retry.
- Successful staging verifies loopback and tailnet HTTPS health plus the container's
  tested revision label, records `current.json`, and publishes the private URL in the job
  summary. HTTP health is not an end-to-end statistical or browser test.
- Production deployment triggers on a **published GitHub release**, uses the
  `production` environment and a generic self-hosted runner, checks out the release
  tag under `~/deployments/lmm-prod`, rebuilds/starts `app`, and curls its health URL.
  A branch push or merged PR alone does not trigger this workflow.
- Uptime checks run on schedule, manual dispatch, and main pushes against the
  configured HTTPS Funnel health URL. HTTP 200 does not verify login, R fitting, or rendering.
- Tailscale **Serve** restricts access to the tailnet; **Funnel** makes the configured
  endpoint publicly reachable. Repository examples describe these distinct choices;
  Compose does not provision or prove either routing state.

## Rollout, failures, and recovery

For an authorized rollout, first inspect the actual running container/image and source
revision, queued/running work, volume paths, and intervening source edits. Wait for active
analyses to finish, stop writes for a consistent backup of the complete store, and retain
the previous image plus matching source/configuration and data backup. Avoid copying a
live DuckDB file as a purported consistent backup.

After replacement, check `docker compose ps`, container logs, and
`curl --fail http://127.0.0.1:8501/_stcore/health`. Verify the served UI, saved evidence,
and task-relevant behavior in an isolated store before claiming a successful deployment.
For rollback, use the retained image/configuration and compatible backup; do not assume
an older engine can resume a newer revision. Worker restart semantics belong to
[workflow execution](workflow-execution-spec.md).

## Compatibility and known gaps

- **Production release** automation does not drain analyses, create backups, or automatically roll
  back, and is not explicitly gated on a successful CI workflow in its YAML.
- Health checks cover HTTP availability only. Current Serve/Funnel routing, runner
  configuration, secrets, and deployed image contents require live verification.
- Historical local validation includes an older image with targeted figure/toolbar
  patches. It does not establish that all newer checkout features run in that image.
- The Dockerfile disables Streamlit CORS/XSRF protection through environment defaults;
  documenting this is not an endorsement of any public exposure configuration.
- Worker/file locks use Unix `fcntl`; native Windows execution is not established.
- Staging backups/releases/rollback tags have no automatic pruning. Interrupted Actions
  jobs may require host inspection; serialization does not guarantee recovery from host
  power loss. A stale running figure record intentionally blocks the activity check.
  Host HTTPS/Serve permission failures require setup by the host administrator.
- Re-running a failed main CI run retries staging only while that SHA is still main.
  Do not manually overwrite `current.json` to adopt an unmanaged existing deployment.

## Source and verification

- Sources: [Dockerfile](../Dockerfile), [Compose](../compose.yml), [Makefile](../Makefile),
  [dependencies](../pyproject.toml), [CI](../.github/workflows/ci.yml),
  [release deployment](../.github/workflows/deploy-prod.yml),
  [uptime checks](../.github/workflows/uptime-check.yml).
- Staging implementation: [deployment script](../scripts/deploy_staging.py),
  [safety and rollback tests](../tests/test_staging_deployment.py). Run
  `python -m pytest -q tests/test_staging_deployment.py` without Docker or user data.
- Checks: `docker compose config --quiet`; Python/UI tests separately from real-R
  `python -m pytest -q -m integration`; renderer tests in an R-enabled environment.
  `make test-container` uses the configured Compose mounts: inspect them first.
- [Validation records](../docs/validation.md) and [release history](../docs/release-history.md)
  are dated evidence, not current deployment status. Documentation-only changes do not
  require a build, restart, or statistical rerun.
