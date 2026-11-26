# Mixed-model workbench

A local Streamlit application and CLI for experimental datasets with a categorical Condition and nested Animal/Section intercepts: `Response ~ Condition + (1 | Animal/Section)`. Polars validates and profiles observations; DuckDB stores uploads, observations, fits, diagnostics, inference, and analysis jobs; an isolated R subprocess estimates models.

## Run

Private source repository: [arijitroy003/lmm](https://github.com/arijitroy003/lmm).
See the [documentation index](docs/README.md), [architecture](docs/architecture.md), and [latest validation record](docs/validation.md).

Install and start Docker with the Compose v2 plugin, then:

```sh
make run
```

Open http://localhost:8501. The initial image build compiles R packages and can take considerable time. `make stop` stops the application without deleting data. The port binds to localhost. This is a single-process local application, not an authenticated multi-user deployment.

For a native installation, use Python 3.11+ and R 4.6.1+:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
Rscript r/install.R
Rscript r/install_diagnostics.R
streamlit run app.py
```

Upload `examples/protocol3-continuous.csv`. Recognized column names map automatically; ambiguous or missing mappings stay blank until resolved. Choose the response type (continuous, count, percentage, proportion, or successes/trials), then select **Upload and start**. Optional settings and data previews are collapsed. Percent/proportion status is never inferred from the numeric range. Invalid data blocks Start; row exclusions require an explicit drop policy. The workflow retains its four persisted decisions:

1. **Data approval:** Start accepts the validated mappings, retained rows, displayed exclusions and warnings.
2. **Model-plan approval:** the same Start click accepts and freezes the displayed plan and settings, then queues candidate screening. Uploading or navigating alone never starts fitting.
3. **Candidate approval:** inspect ML AIC, numerical validity, DHARMa tests, model summaries, normal Q–Q/residual-versus-fitted plots for Gaussian, and performance check plots. Choose an eligible model and select Proceed; final inference uses that chosen model from the saved checkpoint.
4. **Export approval:** inspect final diagnostics, primary omnibus inference, marginal means, and Tukey comparisons for more than two groups. Build the publication figure here. Approval unlocks a ZIP containing tables, plots, results, and the decision/provenance manifest.

The six-stage visual map and read-only evidence remain. Start records the first two decisions; candidate and results review retain separate **Proceed** buttons. Older revisions paused at data or model-plan review retain their existing Proceed controls. No reviewer name, signature, checkbox, or required note is needed. Diagnostic warnings remain visible and attached to provisional results; numerical failures, missing evidence, and incomplete or non-estimable inference block approval.

The background worker persists progress events and logs, with elapsed time, heartbeat, and a per-stage timeout. It does not invent a fitting percentage. Cancel stops the R process; an explicit retry starts a new attempt from the last approved boundary. Closing the browser does not stop a running stage. After an app/container restart, opening the app starts recovery: in-flight attempts become interrupted and require retry; queued work can resume.

P-value tables show the full stored numeric value from `0.0001` through `1`, and `<0.0001` below that cutoff. No upper-bound abbreviation is used. New fits use full-precision R JSON serialization. Raw JSON and standard CSV exports retain unrounded numbers, including very small values in scientific notation; companion `*-report.csv` tables use the display labels. Model-summary text and plot annotations remain the original R output. Display formatting never changes statistical decisions.

Saved revisions reopen from the sidebar. Revising data or mapping resets every approval. Settings-only changes retain data approval when data and engine are unchanged, and reset the model plan and later gates. Prior revisions remain in the audit history. SHA-256 checks bind approvals to the data, configuration, engine, and saved evidence. Start and Proceed decisions and timestamps are recorded automatically. Historical reviewer metadata remains preserved, but new steps require no identity or signature.

The one-shot CLI remains available for scripted analysis; it does not create a gated approval chain or approved export:


```sh
python -m pipeline examples/protocol3-continuous.csv --animal mouse --section section --fov fov --condition tx --response intensity --outcome continuous --output analysis.json
```

CLI retains `--subject` / `--treatment` aliases and supports `--scale percent|proportion`, `--successes`, `--trials`, `--bootstrap`, `--bootstrap-replicates` (500–10,000), `--bootstrap-timeout` (default 7,200 seconds), `--missing drop`, `--additive`, `--simulations`, `--seed`, `--store`, and `--model-family` for an explicit eligible-model choice. Without a choice it uses the diagnostic-based recommendation; CLI results do not constitute human visual review. Use the guided workflow export to retain diagnostic plot files. It returns nonzero on execution failure or incomplete inference. Column selectors use normalized snake_case names. Run from this source checkout; R scripts and the schema are repository resources.

## Data and model rules

- Accept CSV, XLS/XLSX (first worksheet), and Parquet up to 200 MiB. Preserve original bytes plus raw and processed Parquet. Reject normalized name collisions. IDs become categorical labels; Excel numeric IDs cannot preserve formatting-only leading zeros.
- Missing IDs, nonnumeric responses, NaN, and infinity are rejected unless row dropping is explicitly selected. All candidates use identical complete observations. Counts must be nonnegative integers. Auto-detection is a suggestion; integer-valued continuous measurements require an override.
- Require at least two treatment levels and two subjects, repeated observations, and a varying response. These checks cannot establish that the experimental design supports causal inference.
- Continuous: compare Gaussian ML with Gamma/log ML when every response is strictly positive. Prefer Gaussian when its diagnostic tests pass; otherwise suggest a candidate with passing tests, using AIC to rank equally acceptable candidates. Review the histogram and diagnostic plots before confirming the model; positive responses alone do not favor Gamma. Refit a selected Gaussian using REML. Screening and final fits are separately recorded. Do not compare final REML AIC with ML AIC.
- Counts: always fit both Poisson/log and negative binomial 2/log. Prefer Poisson when diagnostic tests pass; otherwise consider diagnostic improvement and AIC. Review dispersion and residual plots before confirming the model. Underdispersion alone is not evidence for NB2. The unconditional sample variance/mean > 1.25 is only a profiling hint, because subject and treatment effects can also increase that ratio.
- Exclude nonconverged fits, non-positive-definite Hessians, nonfinite AIC, and incomplete diagnostic evidence from selection. Singular fits are recorded; lme4 convergence messages can also exclude a candidate. If no candidate is eligible, preserve evidence and return no inference. If candidates are numerically valid but all fail diagnostic tests, display a provisional AIC-ranked suggestion with warnings; the reviewer may choose an eligible alternative. No skewness or AIC-difference cutoff is invented for the protocol’s qualitative guidance.
- Simulate DHARMa residuals for each candidate and final Gaussian refit, recording uniformity, two-sided dispersion, one-sided overdispersion, and outlier tests. `overall_pass` means no test rejected at .05; it is not proof of model adequacy. Failed diagnostic screens produce provisional-inference warnings rather than silently substituting a model. Simulation settings and package versions are included in JSON.
- Explicit percentages/proportions: normalize to [0,1], fit Gaussian and beta (ordered beta when endpoints occur). Gaussian preference requires acceptable diagnostics, conditional predictions and 95% EMM intervals within bounds, and no more than 10% of observations at ≤0.05 or ≥0.95. Otherwise recommend an eligible beta-family alternative, preserving reviewer choice. No shared cross-family AIC ranking is shown for bounded outcomes.
- Successes/trials: validate integer counts, positive unequal denominators and 0 ≤ successes ≤ trials; fit beta-binomial. Stored and plotted response values retain the declared proportion/percent scale.
- Set sum contrasts before fitting. Gaussian uses the lmerTest Type III F-test with explicit Satterthwaite degrees of freedom for both ANOVA and EMMs/contrasts. GLMM primary inference is the full-versus-null Condition LRT with identical data, family and random structure.
- Optional GLMM bootstrap simulates under the null and refits both models, reporting `(exceedances+1)/(replicates+1)`, Monte Carlo SE and a binomial interval. It is off by default. A failure, timeout or interruption leaves bootstrap incomplete and retryable; it never becomes completed LRT inference. Successful bootstrap becomes primary, with LRT retained.
- Two conditions require omnibus results and EMMs, with no pairwise table. More conditions require all Tukey-adjusted comparisons. Log-link contrasts are ratios, beta-family contrasts odds ratios, or explicitly requested additive response differences. Pairwise GLMM tests are separately labelled Wald tests, even when the omnibus is bootstrapped. EMMs condition on zero random effects.

The app intentionally does not infer offsets/exposure, zero inflation, random slopes, additional covariates, or longitudinal correlation structures. Count rates with unequal exposures need an extended model specification. AIC selection and post-selection inference require scientific review.

## Updated RG protocol

Sources: `docs/RG_LMM_Protocol_3.docx` and `docs/script_violin_bar_chart.docx`; protocol `rg-3`, results/configuration contract 3. Companion script functionality is implemented in `r/analysis.R`, `r/inference.R`, and `r/figure.R`.

New runs require Animal, Section, FOV, Condition and Response or successes/trials. Composite Animal–Section–FOV identifiers must be unique. Exclusions are calculated once by preprocessing and persisted with source-row references. Original input bytes, column names, mappings, units and hierarchy summaries remain available. Mapping or scale changes invalidate carried data approval.

Candidate IDs bind family, formula, random structure, attempt and checkpoint checksum. **Refit without section** is available only when Section SD is negligible (1e-4 relative to Gaussian residual SD, or 1e-4 on the GLMM link scale) while Animal remains non-negligible. It is an explicit sub-operation of Candidate review; it appends evidence without erasing the original. Gate 3 approves the exact candidate. New structural problems in the final fit block progression; Animal is never removed automatically.

Results review includes the publication figure builder: retained FOV violins, one arithmetic mean per animal and condition, outline EMM bars with ±1 SE. Two groups use the primary omnibus p-value bracket; larger designs show the omnibus separately and all adjusted pairwise brackets, including nonsignificant comparisons. Axis titles/units, multiline group labels, order, colors and an optional maximum are editable. Limits that hide observations, uncertainty or brackets are rejected. Figures use at least 3.6 inches square, PNG at 300 dpi and vector PDF.

Figure versions are immutable and separate from statistical revisions. Changing presentation regenerates figures only; it neither refits models nor resets approvals. Failed figure attempts persist and can be retried. The selected version, settings, result checksum, renderer hash and timestamp are included in the Gate 4 approved bundle. JSON/CSV numeric exports remain unrounded.

The six-stage navigator, completed-stage read-only views and Compact/Comfortable spacing remain. New analyses combine the first two decisions into Upload and start; candidate and results approvals remain explicit. Bootstrap stays in Final inference; figure creation stays in Results review. Historical Mouse/TX results, family-only choices and ANOVA tables remain readable with original provenance, but new protocol execution requires a new revision.

## Persistence

`data_store/data.duckdb` retains the original analysis tables and adds `workflow_runs`, `workflow_approvals`, `workflow_attempts`, `workflow_events`, and `workflow_artifacts`. Initialization is additive and preserves earlier one-shot history. Each result transition writes transactionally. `workflow_candidates`, `workflow_candidate_batches`, `workflow_figures` and `workflow_figure_attempts` add exact-candidate checkpoints and independent presentation history. Existing observation rows receive nullable hierarchy/count columns through additive migrations. `workflow_model_choices` stores the approved model separately from the immutable screening recommendation, including its selection timestamp. Short database access is serialized across UI threads and cooperating local CLI processes; one worker holds an exclusive lifetime lock per data store.

Original files and Parquet snapshots live under `data_store/uploads/<upload_id>/`. Stage input/configuration, R checkpoints, result JSON, residual plots, and stdout/stderr live under `data_store/runs/<run_id>/<attempt_id>/`. Checkpoints are produced locally by the worker, hashed, and rechecked before reuse. These directories contain uploaded data; remove them only when you intend to erase local history. Back up the entire `data_store` with the app stopped. The default approved export excludes raw observations and R checkpoint objects.

Do not use the same data store concurrently with older app versions that lack the database lock. This local worker design supports one application instance; a distributed deployment requires a separate job service and authentication.

## Verification

```sh
python -m pytest -q
python -m pytest -q -m integration
# Or run all tests in the R-enabled container:
make test-container
```

Python tests cover parsing, preprocessing, transactional persistence, all four approval gates, Streamlit interactions, revision invalidation, changed evidence, cancellation, timeout, exclusive worker ownership, restart recovery, and rejection of invalid inference. Integration tests run real continuous and overdispersed count data through both the one-shot and staged R workflows, checking ML screening, saved checkpoints, contrasts, REML refit, GLMM reuse, inference, routing, plots, and approved exports. They skip when R is absent; installing only some R packages causes an explicit failure. The Docker image has been built and the complete suite has passed in its R-enabled environment; see the verification record below.

Dependencies have compatibility bounds; the image pins R 4.6.1 by image digest but CRAN/Python resolutions are not fully locked. Analysis provenance records installed R versions; freeze the built image digest and dependency resolution for a regulated or long-lived reproduction.

Method references: [glmmTMB fit diagnostics](https://glmmtmb.github.io/glmmTMB/articles/troubleshooting.html), [DHARMa reference](https://www.stat.ethz.ch/CRAN/web/packages/DHARMa/refman/DHARMa.html), and [emmeans transformations](https://rvlenth.github.io/emmeans/articles/transformations.html).

### Earlier local Docker verification (before the protocol update)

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

### Protocol update verified on 23 November 2026

The updated Docker app is healthy at http://127.0.0.1:8501. The container suite passed **52 tests with zero skips**, including all four model families, both count candidates without a Poisson-overdispersion prerequisite, alternative-model selection, ML screening/Gaussian REML inference, the simple Proceed controls, schema migration, and export evidence.

The exact deployment image also completed a sample workflow that recommended Gaussian, approved Gamma, ran Gamma inference, and exported the bundle. Its source hashes match the tested workspace. All existing database table counts and revision states were preserved, and all 66 existing evidence files retained their SHA-256 hashes. This update adds the `workflow_model_choices` table without altering existing tables.

Evidence is saved in `logs/protocol-tests.log`, `logs/protocol-smoke.json`, `logs/protocol-smoke.zip`, `logs/protocol-before.json`, and `logs/protocol-after.json`. Source and data backups are under `logs/backups/pre-protocol-*-20261123.tar.gz`; the earlier image is retained as `lmm-protocol:rollback-20261123`. The human-readable implementation patch is `logs/protocol-changes.patch`.

### Evidence spacing

Guided review defaults to **Compact** evidence spacing: a compact stage navigator, tighter section spacing, and denser tables. Select **Comfortable** under **Evidence spacing** in the sidebar to restore the more spacious layout. This is a display preference only; it does not change saved revisions, model selection, p-value formatting, diagnostic warnings, or the one-click Proceed gates.


### Guided review layout

The workbench presents each saved revision as a six-stage guided workspace. A stage navigator stays beside the active review, with explicit Complete, Awaiting review, Queued, Running, Locked, and failure states. The context header shows the actual filename, retained observations, subjects, treatment levels, and revision. Progress counts persisted decisions and saved execution stages, not estimated fitting time.

Completed stages can be revisited without changing approvals. Future stages remain locked. Only the current review offers its one-click Proceed action; selecting a navigation item never starts R or authorizes a transition. The current stage advances when the worker saves new evidence. Reloading a saved revision restores its server-side state.

Candidate review places the model selector, ML comparison, and selected-model diagnostic values together. Detailed model summaries and plots remain in expandable evidence sections. Final review separates response-scale means, pairwise comparisons, and ANOVA from candidate screening. Numerical failures block progress; diagnostic warnings remain visible and continue to mark provisional results. No reviewer identity, signature, checkbox, or required rationale is added.

The layout reuses the existing statistical protocol, workflow state machine, engine identity, p-value formatting, and export controls. The application code change does not invalidate existing approvals. Evidence spacing remains selectable in the sidebar. Execution views report actual worker heartbeats and R event milestones, with cancellation and retry at the existing approved boundaries.

Validated locally on 26 November 2026: the R-enabled Docker suite passed **79 tests with zero skips**. An isolated browser workflow completed all four Proceed gates with the real worker, downloaded the approved bundle, and restored the export after refresh. Seven focused UI tests also passed after the final spacing adjustment. The deployed page passed desktop/mobile and read-only navigation checks. Docker health and `pip check` passed; all 7 saved revisions, database table counts, and 116 evidence-file hashes were unchanged, as was the engine identity.

Evidence: `logs/guided-layout-tests.log`, `logs/guided-layout-build.log`, `logs/guided-layout-browser.json`, `logs/guided-layout-deployed-browser.json`, and `logs/guided-layout-before.json` / `logs/guided-layout-after.json`. Screenshots are in `logs/guided-layout-deployed.png` and `logs/guided-layout-deployed-mobile.png`. The preceding image is retained as `lmm-guided:rollback-20261126`.

### Protocol 3 local release — 26 November 2026

At that release, the local app at `http://127.0.0.1:8501/` ran the tested `lmm-protocol3:release-20261126` image. The subsequent Upload and start release is documented in [the latest validation record](docs/validation.md). The exact deployment image passed **109 tests with zero skips**, `pip check`, and R package checks. Coverage includes all seven model families, Satterthwaite/direct-R LRT agreement, exact checkpoints, a real explicit Section refit followed by REML, bootstrap reproducibility/failure handling, historical adapters, the existing guided UX, and publication figures. Two independent 500-replicate bootstrap validations completed with zero failed fits; the tested bootstrap inference source matches the release.

Isolated two- and four-condition browser workflows completed all four Proceed gates, figure generation, approved bundle download and refresh restoration. The four-condition figure contains all six adjusted comparisons. PNGs were checked at 300 dpi and PDFs confirmed as vector output; both were visually inspected. Fresh mobile layout and Compact/Comfortable spacing were verified. Failed-bootstrap details and saved diagnostic evidence remain visible within Final inference, with Retry available.

Deployment preserved **all original database rows, 8 saved revisions and 141 evidence-file checksums**. No analyses were active during the rollout. The live app's historical approved export and Protocol 3 creation form were checked without saving new user analyses. New nullable hierarchy fields and four candidate/figure tables were added without rewriting historical rows.

Verification: `logs/protocol3-deployment.json`, `logs/protocol3-acceptance-tests.log`, `logs/protocol3-figure-validation.json`, `logs/protocol3-deployed-browser.json`, `logs/protocol3-restoration.json`, and `logs/protocol3-before.json` / `logs/protocol3-after.json`. The source manifest is `logs/protocol3-final-source.json`; the implementation diff is `logs/protocol3-changes.patch`.

Rollback image: `lmm-protocol3:rollback-20261126`. Pre-release source and data archives are `logs/backups/pre-protocol3-source-20261126.tar.gz` and `logs/backups/pre-protocol3-data-20261126.tar.gz`. Restoring the old application requires restoring its matching database backup with the app stopped; retain any later analyses separately before rollback. The temporary preview service was stopped; port 8501 remains the local app.

### Upload and start release — 26 November 2026

New analyses combine data and model-plan acceptance into one **Upload and start** action. Named mappings are suggested without positional guessing; response scale remains explicit, invalid data blocks execution, and detailed settings/previews are collapsed. Candidate selection and final export still require explicit approval. The R-enabled container suite passed **115 tests**. The isolated real-browser workflow and deployed upload view passed, with statistical engine identity and existing saved analyses preserved. See [validation](docs/validation.md) for coverage and limitations.
