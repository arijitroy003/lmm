# Initial repository import

This project was developed locally before Git was initialized. The import records the current implementation in component-sized commits; it does not
reconstruct or backdate the original development history.

## Atomic commit groups

1. **build: bootstrap local Python/R and Docker runtime** — packaging, Docker,
   Compose, Make targets, Streamlit configuration and ignore policies.
2. **feat: add validated hierarchy ingestion and DuckDB persistence** — Polars
   preparation, schema, storage and synthetic sample fixtures.
3. **feat: add protocol 3 model fitting and inference** — R helpers, Python
   execution bridge, CLI, display formatting and direct statistical tests.
4. **feat: add persisted review workflow and publication figures** — worker,
   exact-candidate approvals, refits, exports, figures and workflow tests.
5. **feat: add guided review and upload-and-start interface** — application,
   navigation, intake controls and UI tests.
6. **docs: document protocols architecture and validation** — README, source
   Word specifications, architecture, validation and this import record.

Each commit uses the user's existing personal SSH signing identity and `arijitroy003@gmail.com`. After pushing,
GitHub's commit verification response must report every introduced commit as
Verified. Local GPG verification alone is not the acceptance criterion.

## Included and excluded content

The import includes source, tests, synthetic Protocol 3 fixtures, infrastructure
configuration and documentation. Local datasets, database/history directories,
exports, logs, backups, virtual environments, local agent configuration and
credentials remain untracked. The older local three-column example is omitted;
use the Protocol 3 fixtures for new analyses.

There is no repository license grant at initial import. The repository is
private. GitHub publication does not deploy or modify the running local app.
