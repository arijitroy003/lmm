# Local release history

[Back to the README](../README.md) · [Latest validation record](validation.md)

These entries preserve earlier local verification reports. Image tags, running-service statements, test counts and file counts describe those releases; they are not a current health check or GitHub CI result. Referenced logs and backups remain local and are not included in Git.

## Earlier local Docker verification (before the protocol update)

The application is running at http://127.0.0.1:8501 in `lmm-lmm_pipeline_app-1`, using image `lmm-lmm_pipeline_app:latest`. Colima provides the Docker runtime (4 CPUs, 8 GiB RAM, 40 GiB expandable data disk). Homebrew Compose and Buildx plugins are installed and registered in Docker's plugin configuration. The native Streamlit process has been stopped; R runs inside the container.

- Container test suite: **35 passed, zero skipped**, including all four UI approvals, cancellation/recovery, changed-evidence rejection, and real continuous/count estimation through both one-shot and staged workflows.
- Real-input UI validation: `M_wrapping_LMM.csv` completed all four Proceed steps through the real background worker and R engine in temporary storage, including a valid export. Mapping: subject `animal_no`, treatment `day_night_1_0`, response `wrapping`, continuous outcome. All 171 rows were retained; Gaussian LMM was selected and refitted with REML, with final diagnostic screens passing. See `logs/wrapping-proceed-validation.json` and `logs/wrapping-proceed-validation.log`. The active user revision was not changed by this validation.
- Python dependency check: no broken requirements.
- R 4.6.1 with lme4 2.1.0, lmerTest 3.2.1, glmmTMB 1.1.15.2, DHARMa 0.5.0, car 3.1.5, emmeans 2.0.4, performance 0.19.0, and jsonlite 2.0.0 loaded successfully.
- Running-container CLI smoke test completed with DuckDB persistence. Both continuous candidates passed diagnostics; Gaussian was selected and refitted with REML, with no analysis warnings.
- Docker health check and host HTTP health endpoint passed. Data and logs remain bind-mounted on the host. Streamlit telemetry is disabled; the container uses `restart: unless-stopped`.

Evidence: `logs/docker-build.log`, `logs/container-tests.log`, `logs/r-dependencies.txt`, `logs/continuous-smoke.json`, and `logs/guided-deployment.json`. The pre-upgrade data store is backed up under `logs/backups/`; `logs/pre-upgrade-evidence.json` records the original table counts and file hashes. The CLI smoke test uses temporary container storage, leaving uploaded-data history unchanged.

```sh
# After a machine restart, start the Docker VM if necessary:
colima start
# Start or inspect the application:
docker compose up -d --wait
docker compose ps
docker compose logs -f
# Rebuild after code changes:
make run
# Watch a saved build log:
tail -f logs/docker-build.log
```

The build required updating the original R 4.4.3 base to the pinned R 4.6.1 image and adding `libuv1-dev` for the current `fs` package. C++ builds use two parallel compiler jobs. The image copies explicit application directories and excludes the uploaded dataset from its build context.

## Protocol update verified on 23 November 2026

The updated Docker app is healthy at http://127.0.0.1:8501. The container suite passed **52 tests with zero skips**, including all four model families, both count candidates without a Poisson-overdispersion prerequisite, alternative-model selection, ML screening/Gaussian REML inference, the simple Proceed controls, schema migration, and export evidence.

The exact deployment image also completed a sample workflow that recommended Gaussian, approved Gamma, ran Gamma inference, and exported the bundle. Its source hashes match the tested workspace. All existing database table counts and revision states were preserved, and all 66 existing evidence files retained their SHA-256 hashes. This update adds the `workflow_model_choices` table without altering existing tables.

Evidence is saved in `logs/protocol-tests.log`, `logs/protocol-smoke.json`, `logs/protocol-smoke.zip`, `logs/protocol-before.json`, and `logs/protocol-after.json`. Source and data backups are under `logs/backups/pre-protocol-*-20261123.tar.gz`; the earlier image is retained as `lmm-protocol:rollback-20261123`. The human-readable implementation patch is `logs/protocol-changes.patch`.

## Evidence spacing

Guided review defaults to **Compact** evidence spacing: a compact stage navigator, tighter section spacing, and denser tables. Select **Comfortable** under **Evidence spacing** in the sidebar to restore the more spacious layout. This is a display preference only; it does not change saved revisions, model selection, p-value formatting, diagnostic warnings, or the one-click Proceed gates.


## Guided review layout

The workbench presents each saved revision as a six-stage guided workspace. A stage navigator stays beside the active review, with explicit Complete, Awaiting review, Queued, Running, Locked, and failure states. The context header shows the actual filename, retained observations, subjects, treatment levels, and revision. Progress counts persisted decisions and saved execution stages, not estimated fitting time.

Completed stages can be revisited without changing approvals. Future stages remain locked. Only the current review offers its one-click Proceed action; selecting a navigation item never starts R or authorizes a transition. The current stage advances when the worker saves new evidence. Reloading a saved revision restores its server-side state.

Candidate review places the model selector, ML comparison, and selected-model diagnostic values together. Detailed model summaries and plots remain in expandable evidence sections. Final review separates response-scale means, pairwise comparisons, and ANOVA from candidate screening. Numerical failures block progress; diagnostic warnings remain visible and continue to mark provisional results. No reviewer identity, signature, checkbox, or required rationale is added.

The layout reuses the existing statistical protocol, workflow state machine, engine identity, p-value formatting, and export controls. The application code change does not invalidate existing approvals. Evidence spacing remains selectable in the sidebar. Execution views report actual worker heartbeats and R event milestones, with cancellation and retry at the existing approved boundaries.

Validated locally on 26 November 2026: the R-enabled Docker suite passed **79 tests with zero skips**. An isolated browser workflow completed all four Proceed gates with the real worker, downloaded the approved bundle, and restored the export after refresh. Seven focused UI tests also passed after the final spacing adjustment. The deployed page passed desktop/mobile and read-only navigation checks. Docker health and `pip check` passed; all 7 saved revisions, database table counts, and 116 evidence-file hashes were unchanged, as was the engine identity.

Evidence: `logs/guided-layout-tests.log`, `logs/guided-layout-build.log`, `logs/guided-layout-browser.json`, `logs/guided-layout-deployed-browser.json`, and `logs/guided-layout-before.json` / `logs/guided-layout-after.json`. Screenshots are in `logs/guided-layout-deployed.png` and `logs/guided-layout-deployed-mobile.png`. The preceding image is retained as `lmm-guided:rollback-20261126`.

## Protocol 3 local release — 26 November 2026

At that release, the local app at `http://127.0.0.1:8501/` ran the tested `lmm-protocol3:release-20261126` image. The subsequent Upload and start release is documented in [the latest validation record](validation.md). The exact deployment image passed **109 tests with zero skips**, `pip check`, and R package checks. Coverage includes all seven model families, Satterthwaite/direct-R LRT agreement, exact checkpoints, a real explicit Section refit followed by REML, bootstrap reproducibility/failure handling, historical adapters, the existing guided UX, and publication figures. Two independent 500-replicate bootstrap validations completed with zero failed fits; the tested bootstrap inference source matches the release.

Isolated two- and four-condition browser workflows completed all four Proceed gates, figure generation, approved bundle download and refresh restoration. The four-condition figure contains all six adjusted comparisons. PNGs were checked at 300 dpi and PDFs confirmed as vector output; both were visually inspected. Fresh mobile layout and Compact/Comfortable spacing were verified. Failed-bootstrap details and saved diagnostic evidence remain visible within Final inference, with Retry available.

Deployment preserved **all original database rows, 8 saved revisions and 141 evidence-file checksums**. No analyses were active during the rollout. The live app's historical approved export and Protocol 3 creation form were checked without saving new user analyses. New nullable hierarchy fields and four candidate/figure tables were added without rewriting historical rows.

Verification: `logs/protocol3-deployment.json`, `logs/protocol3-acceptance-tests.log`, `logs/protocol3-figure-validation.json`, `logs/protocol3-deployed-browser.json`, `logs/protocol3-restoration.json`, and `logs/protocol3-before.json` / `logs/protocol3-after.json`. The source manifest is `logs/protocol3-final-source.json`; the implementation diff is `logs/protocol3-changes.patch`.

Rollback image: `lmm-protocol3:rollback-20261126`. Pre-release source and data archives are `logs/backups/pre-protocol3-source-20261126.tar.gz` and `logs/backups/pre-protocol3-data-20261126.tar.gz`. Restoring the old application requires restoring its matching database backup with the app stopped; retain any later analyses separately before rollback. The temporary preview service was stopped; port 8501 remains the local app.

## Upload and start release — 26 November 2026

New analyses combine data and model-plan acceptance into one **Upload and start** action. Named mappings are suggested without positional guessing; response scale remains explicit, invalid data blocks execution, and detailed settings/previews are collapsed. Candidate selection and final export still require explicit approval. The R-enabled container suite passed **115 tests**. The isolated real-browser workflow and deployed upload view passed, with statistical engine identity and existing saved analyses preserved. See [validation](validation.md) for coverage and limitations.
