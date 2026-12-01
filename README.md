---
title: Mixed-Model Workbench
emoji: 🔬
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# Mixed-model workbench

A local application for analysing experimental measurements with **linear and generalized linear mixed models (LMMs/GLMMs)**. Upload a dataset, review candidate models, and export results and publication figures.

Built with **Streamlit**, **Polars**, **DuckDB**, and **R**. The default Protocol 3 model accounts for sections nested within animals:

```r
Response ~ Condition + (1 | Animal/Section)
```

[Quick start](#quick-start) · [Example flow](#example-flow) · [Data requirements](#data-requirements) · [CLI](#command-line-analysis) · [Documentation](#documentation)

## Quick start

Start Docker with the Compose v2 plugin, then clone the private repository using your GitHub access:

```sh
git clone git@github.com:arijitroy003/lmm.git
cd lmm
make run
```

Open **[localhost:8501](http://localhost:8501)**. The first build compiles R packages and can take several minutes. If you already have the checkout, run `make run` from its root.

| Action | Command |
| --- | --- |
| Build and start Production (`localhost:8501`) | `make run` (or `make prod`) |
| Build and start Staging (`localhost:8502`) | `make stage` |
| Start an existing image | `docker compose up -d --wait` |
| Check service status | `docker compose ps` |
| Follow application logs | `docker compose logs -f` |
| Stop Production / Staging | `make stop` / `make stop-stage` |

### Accounts and environments

Configured users log in to isolated workspaces. Admins manage accounts, quotas,
maintenance, audit records, and workspace purges. Retention days are stored metadata;
automatic retention cleanup is not implemented. Quotas block new UI analyses when
usage reaches the limit, rather than enforcing a hard limit on every write.
See the [user management contract](specs/user-management-spec.md) for setup and limits.

Compose names the normal service “Production” (8501) and provides an isolated staging
service (8502). These commands run the current checkout; service names do not establish
which revision is deployed. Successful CI for pushes to `main` automatically deploys
the tested revision to private staging at `https://<host-tailnet-name>:8443`, with
separate persistent data and rollback backups. PR checks do not deploy. Production
continues to deploy only when a GitHub release is published.

Tailscale Serve is private to the tailnet; Funnel makes an
endpoint publicly reachable. Neither is enabled by Compose itself. See the
[deployment contract](specs/deployment-spec.md) before configuring access or releases.

<details>
<summary>Native installation without Docker</summary>

Use Python 3.11+ and R 4.6.1+ with the system libraries needed by the R packages. Run these commands from the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
Rscript r/install.R
Rscript r/install_diagnostics.R
streamlit run app.py
```

See the [Dockerfile](Dockerfile) for the system-library dependencies used by the container.

</details>

## Example flow

Use the included **[synthetic continuous dataset](examples/protocol3-continuous.csv)**. It contains **720 FOV observations, 30 animals, 90 sections, and two conditions (`C1`, `C2`)**. Both conditions occur within each animal; no rows are excluded with the default mappings.

```mermaid
flowchart TD
    A[Upload sample and confirm response type] --> B[Upload and start]
    B --> C[Automatic candidate screening]
    C --> D[Review candidates and select a model]
    D -->|Proceed to final inference| E[Automatic final fitting and inference]
    E --> F[Review results and generate a figure]
    F -->|Proceed to export| G[Download approved results and figures]
```

### 1. Upload and start

Upload `examples/protocol3-continuous.csv` and choose **Continuous measurement**. The app recognizes these column names automatically:

| Analysis role | Sample column |
| --- | --- |
| Animal | `mouse` |
| Section | `section` |
| FOV | `fov` |
| Condition | `tx` |
| Response | `intensity` |

Keep the default settings and bootstrap **off**. Check the data summary and displayed starting plan, then select **Upload and start**. This accepts the validated data and model plan and queues screening; there are no separate initial Proceed steps.

The sample's values fall within 0–100, so the app asks you to confirm whether they are percentages. They are synthetic continuous intensities: keep **Continuous measurement**. Leave the extra `successes` and `trials` columns unused for this example.

### 2. Review the candidate model

Wait for screening to finish. In **Candidate review**, inspect the numerical checks, diagnostic tests, and plots. This strictly positive sample allows Gaussian and Gamma candidates.

For this walkthrough, select an eligible **Gaussian_LMM** candidate under **Model for final inference**, then select **Proceed to final inference**. If a candidate is blocked, inspect its evidence before continuing. The selected Gaussian model is refitted with REML; the app pauses again when final results are ready.

### 3. Review results and create a figure

Review the primary Condition test, estimated marginal means (EMMs), and final diagnostics. For this two-condition example, expect **two EMMs and an omnibus test**; a pairwise table is not required.

In the figure builder, use:

| Setting | Example value |
| --- | --- |
| X-axis title | `Condition` |
| Displayed label for `C1` | `Condition 1` |
| Displayed label for `C2` | `Condition 2` |
| Y-axis title / units | `Synthetic intensity (a.u.)` |
| Order and colours | Keep the defaults |
| Optional y-axis maximum | Leave blank |

Select **Generate preview**. The figure combines FOV distributions, hollow circles for animal-condition means, and outline bars showing final-model EMMs ±1 SE. Its comparison bracket uses the persisted primary Condition p-value.

### 4. Approve and download

Select **Proceed to export** to enable the approved bundle and figure downloads:

- **Analysis ZIP:** numeric tables, readable companion tables, diagnostics, methods text, decisions, and provenance; includes the selected figure version when available.
- **PNG:** publication figure at 300 dpi.
- **PDF:** vector publication figure.

Changing labels, colours, or axis titles creates a new figure version without refitting the model. After switching saved figure versions, allow the preview to finish updating before downloading; see the [known timing limitation](docs/validation.md#earlier-protocol-3-e2e-coverage).

## Data requirements

Accepts **CSV, XLS/XLSX, and Parquet up to 200 MiB**. Excel imports use the first worksheet. Column selectors use normalized snake_case names. The
[data transformation specification](specs/data-transformation-spec.md) owns the detailed
validation, exclusion, recoding, and CLI rules.

- Map **Animal, Section, FOV, Condition, and Response**, or successes/trials instead of Response. Unknown or ambiguous mappings require a choice.
- Each **Animal–Section–FOV** combination must be unique. Section IDs may repeat across animals, and FOV IDs may repeat across sections.
- The nested model needs repeated FOV observations within sections and multiple sections for at least some animals. One section average per row cannot separate Section variation from observation variation.
- At least two animals, two conditions, and a varying response are required. These checks do not establish that a design supports causal inference.
- Missing or invalid rows are rejected by default. Exclusions require the explicit **Drop rows explicitly** setting.
- Declare percentages/proportions explicitly; the app never infers their scale from numeric range alone. Successes/trials must be integers with positive trials and `0 ≤ successes ≤ trials`.

## Models and safeguards

The [statistical analysis specification](specs/statistical-analysis-spec.md) defines
candidate families, nested effects, diagnostics, ML screening/REML final fitting,
Satterthwaite/LRT/bootstrap inference, and explicit Section refits. Numerical failures
block progression; diagnostic warnings remain attached to provisional results.

[Reporting/export](specs/reporting-export-spec.md) defines full-precision numeric
exports and readable table p-values. The [figure specification](specs/figure-generation-spec.md)
defines the separate two-decimal figure annotations and deterministic plot layers.

## Saved analyses and recovery

The six-stage navigator keeps completed evidence readable and future stages locked. Navigation never starts analysis. Open saved revisions from the sidebar; **Compact/Comfortable** spacing changes presentation only.

| Location | Contents |
| --- | --- |
| `data_store/data.duckdb` | Analyses, model results, decisions, and workflow state |
| `data_store/uploads/` | Original files, raw/processed snapshots, and exclusions |
| `data_store/runs/` | Fit attempts, R checkpoints, diagnostics, and execution logs |
| `data_store/figures/` | Immutable figure versions and manifests |
| `logs/` | Local build, validation, and operational artifacts |

In authenticated mode, these analysis paths sit beneath `data_store/users/<username>/`.
The base store separately holds account, governance, and audit files. These local
directories and uploaded datasets are excluded from Git. Back up the complete `data_store/` with the app stopped. Data or mapping revisions reset prior approvals; settings-only revisions may retain data approval when data and engine are unchanged.

Closing the browser does not stop a running fit. Use **Cancel** to stop execution. After an app restart, interrupted work requires an explicit retry; queued work can resume. Progress shows actual stages, events, and worker heartbeats.

## Command-line analysis

With the native Python/R dependencies installed, run from the repository root:

```sh
python -m pipeline examples/protocol3-continuous.csv \
  --animal mouse --section section --fov fov \
  --condition tx --response intensity \
  --outcome continuous --output analysis.json
```

The CLI performs a one-shot analysis; it does not create the guided approval chain or an approved UI export. Use `python -m pipeline --help` for options, including explicit model choice, response scale, successes/trials, bootstrap, and missing-row handling. The older `--subject` and `--treatment` aliases remain supported.

## Testing

```sh
# Python and Streamlit UI checks in the development environment
python -m pytest -q -m 'not integration'

# Real-R checks with R and all statistical/renderer packages installed
python -m pytest -q -m integration

# Full suite in an appropriately prepared environment
python -m pytest -q
```

`make test-container` runs the suite using the configured Compose service and mounts;
inspect those paths first and use isolated test stores. R tests skip when R is absent;
partial dependency installations can fail. GitHub CI runs Python/UI checks and a Docker
build, not the full real-R suite. The [validation record](docs/validation.md) contains
dated local results, including the 1 December figure-preview checks; these are not a
claim about current CI or production. Documentation changes do not require refitting.

Python/CRAN resolutions are not fully locked. See [deployment](specs/deployment-spec.md)
for dependency provenance and [AGENTS.md](AGENTS.md) for choosing verification checks.

## Documentation

| Guide | Contents |
| --- | --- |
| [Project specifications](specs/README.md) | Canonical contracts, source entrypoints, gaps, and tests |
| [Agent guidance](AGENTS.md) | Task routing, invariants, development, and delivery rules |
| [Statistical methods](docs/statistical-methods.md) | Method overview and source requirements |
| [Architecture](docs/architecture.md) | Components, workflow boundaries, and persistence |
| [Validation](docs/validation.md) | Test coverage, browser verification, and known limitations |
| [Release history](docs/release-history.md) | Archived local deployment reports |
| [Protocol 3](docs/RG_LMM_Protocol_3.docx) | Current statistical source specification |
| [Figure specification](docs/script_violin_bar_chart.docx) | Publication chart requirements |
| [Documentation index](docs/README.md) | All guides and historical specifications |
