# Deployment specification

## Purpose and status

Read this before changing runtime packaging, environment settings, releases, or rollback.
This owns execution topology and operational checks; [user management](user-management-spec.md)
owns access rules and [persistence](persistence-provenance-spec.md) owns stored evidence.
Inspected source: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.
Checked-in configuration, a running local image, and production are separate versions.

## Inputs, outputs, and defaults

| Entry point | Checked-in behavior |
| --- | --- |
| `make run` / `make prod` | Compose build/start in background; normal service uses port 8501 |
| `make stage` | Build/start `lmm_pipeline_stage` under the `stage` profile on port 8502 |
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

- Release automation does not drain analyses, create backups, or automatically roll
  back, and is not explicitly gated on a successful CI workflow in its YAML.
- Health checks cover HTTP availability only. Current Serve/Funnel routing, runner
  configuration, secrets, and deployed image contents require live verification.
- Historical local validation includes an older image with targeted figure/toolbar
  patches. It does not establish that all newer checkout features run in that image.
- The Dockerfile disables Streamlit CORS/XSRF protection through environment defaults;
  documenting this is not an endorsement of any public exposure configuration.
- Worker/file locks use Unix `fcntl`; native Windows execution is not established.

## Source and verification

- Sources: [Dockerfile](../Dockerfile), [Compose](../compose.yml), [Makefile](../Makefile),
  [dependencies](../pyproject.toml), [CI](../.github/workflows/ci.yml),
  [release deployment](../.github/workflows/deploy-prod.yml),
  [uptime checks](../.github/workflows/uptime-check.yml).
- Checks: `docker compose config --quiet`; Python/UI tests separately from real-R
  `python -m pytest -q -m integration`; renderer tests in an R-enabled environment.
  `make test-container` uses the configured Compose mounts: inspect them first.
- [Validation records](../docs/validation.md) and [release history](../docs/release-history.md)
  are dated evidence, not current deployment status. Documentation-only changes do not
  require a build, restart, or statistical rerun.
