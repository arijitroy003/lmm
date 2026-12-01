# Agent guidance

## Project and scope

This workbench analyses nested experimental observations using LMMs/GLMMs.
The stack is Streamlit, Polars, DuckDB, Python 3.11+, and R with lmerTest/glmmTMB,
DHARMa, emmeans, and ggplot2. It supports local shared or authenticated workspaces.
Read only the relevant contracts in [specs/](specs/README.md), then inspect current
implementation and tests before editing. Specs identify their inspected source revision;
they are not proof of the current running version or a substitute for code inspection.
Report conflicts among user decisions, protocols, specs, code, and tests explicitly.
Do not silently expand a task to implement an unrelated documented gap.

## Directory map and task routing

| Area | Entry points | Read first |
| --- | --- | --- |
| Authentication/admin | `db/auth.py`, `pipeline/admin_ui.py`, `app.py` | [User management](specs/user-management-spec.md) |
| Runtime/release | `Dockerfile`, `compose.yml`, `scripts/deploy_staging.py`, `.github/workflows/` | [Deployment](specs/deployment-spec.md) |
| Guided UI | `app.py`, `pipeline/intake_ui.py`, `pipeline/review_ui.py` | [UX](specs/ux-spec.md) |
| Input/CLI | `pipeline/preprocessing.py`, `pipeline/__main__.py` | [Data transformation](specs/data-transformation-spec.md) |
| Models/inference | `r/analysis.R`, `r/protocol.R`, `r/inference.R` | [Statistics](specs/statistical-analysis-spec.md) |
| Gates/execution | `pipeline/workflow.py`, `pipeline/worker.py`, `pipeline/engine.py` | [Workflow](specs/workflow-execution-spec.md) |
| Storage/integrity | `pipeline/storage.py`, `db/schema.sql` | [Persistence](specs/persistence-provenance-spec.md) |
| Tables/bundles | `pipeline/reporting.py`, workflow export | [Reporting](specs/reporting-export-spec.md) |
| Publication figures | `pipeline/figures.py`, `r/figure.R` | [Figures](specs/figure-generation-spec.md) |

`tests/` holds Python/UI and R integration cases; `examples/` has synthetic data.
`docs/` holds source protocols, concise guides, and dated validation/release evidence.
`data_store*` and `logs*` are local operational data, not source fixtures.

## Statistical and workflow invariants

- Preserve Gaussian ML screening and REML final fitting; do not compare their AICs.
- Structural removal requires explicit review/refit; never drop Animal automatically.
- Approve the exact candidate/checkpoint, preserving original screening/refit evidence.
- Keep retained rows identical across applicable model comparisons and null fits.
- Keep requested incomplete bootstrap visibly incomplete; never silently substitute LRT.
- Figure generation consumes persisted tests/estimates and never fits models or raw tests.
- Keep numeric exports unrounded; table and figure p-value display policies differ.
- Navigation never authorizes execution. Preserve the six stages and persisted decisions.
- Upload and start authorizes the initial two gates; candidate/results approval stays explicit.
- Presentation changes preserve statistical approvals and do not change the engine identity.
- Preserve warnings, provisional status, checksums, historical methods, and compatibility.

## User data and isolation

Protect uploads, credentials, saved analyses, unrelated edits, and tenant boundaries.
Check `git status` before editing; stage explicit task files and inspect the staged diff.
Never commit user datasets, `.env`, auth files, stores, logs, exports, or private keys.
Use synthetic fixtures and isolated temporary stores for tests and browser walkthroughs.
Do not purge, migrate, overwrite, or reuse a real user's workspace as a test fixture.
An admin helper is not inherently role-enforced; preserve checks at its callers.
Do not treat retention metadata as implemented cleanup or UI quotas as hard storage limits.

## Development and verification

Run commands from the repository root. Native setup uses a virtualenv:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
Rscript r/install.R
Rscript r/install_diagnostics.R
streamlit run app.py
```

Choose checks for the behavior changed; these commands are defined by the current code:

```sh
python -m pytest -q -m 'not integration'
python -m pytest -q -m integration
python -m pytest -q tests/test_review_ui.py tests/test_intake_ui.py
python -m pytest -q tests/test_figure_renderer.py
python -m pytest -q
docker compose config --quiet
```

Python/UI checks cover validation, state, and Streamlit AppTest behavior.
Statistical changes need real-R integration and relevant direct-R reference agreement.
Renderer changes need R-enabled figure tests and PNG/PDF/saved-result preview inspection.
UI layout changes need served desktop/mobile browser checks; AppTest is not visual QA.
R tests may skip without R; partial dependency installs can fail. Report skips and limits.
GitHub CI runs non-integration tests and a Docker build; it does not run the full R suite.
`make test-container` uses configured Compose mounts; inspect them before running it.
Use isolated stores and avoid builds/restarts solely for documentation changes.
For docs, check links, referenced symbols/test names/commands, Markdown, and scope.
Do not rerun statistical analyses just to validate prose.

## Local rollout

`make run` builds/starts the normal Compose service on loopback port 8501;
`make stage` uses port 8502 with separate mounts. These mutate the local runtime.
Before an authorized rollout, inspect served image/source, store paths, active/queued
work, and intervening edits. Wait for active work, retain source/data backups and a
rollback image, and make a consistent store backup while writes are stopped.
Verify container logs/health, HTTP health, and the relevant served UI behavior afterward.
Do not call a source fix deployed until its running version and behavior are verified.
Tailscale Serve is tailnet-private; Funnel is publicly reachable. Inspect actual routing.
Published GitHub releases trigger production deployment; this file grants no permission
to publish releases, expose services, change access, or deploy outside the authorized task.
Successful CI pushes to main deploy private staging; PR and stage-branch runs do not.

## Verified commits and destination checks

For every GitHub PR or GitLab MR created/updated for the user, sign all Codex-authored
or rewritten commits using the user's existing signing identity, including drafts.
Check Git signing configuration before committing. Never disable signing or fall back
to unsigned commits. Do not create/register keys or change identity without authorization.
After pushing, inspect every commit introduced by the request on its destination platform.
GitHub/GitLab must report the applicable commits as **Verified**; a local signature,
verified email, successful push, or passing CI alone is insufficient.
Disclose any unverified introduced commits. If verification fails or is unavailable,
report the exact prerequisite/blocker and do not call delivery fully complete/verified.
Preserve unrelated and third-party history; do not rewrite it just to obtain a badge.
Before an authorized rewrite of a task-owned published branch, check for intervening
changes and use force-with-lease. Ordinary additions should append without rewriting.
Keep commits atomic at the requested review boundary; do not include unrelated files.

## Documentation maintenance

Update the owning spec when behavior changes; cross-link other specs instead of duplicating rules.
Keep README and docs guides concise; retain existing documentation URLs and source documents.
Preserve dated validation/release provenance and label new evidence with its actual scope.
Separate implemented behavior, unmet requirements, and unverified runtime assumptions.
Do not describe historical tests as current validation or a built image as production.
Routine authorized work does not acquire an extra approval gate from this file.
