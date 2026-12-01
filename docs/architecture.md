# Architecture

The workbench combines a Streamlit review UI, Polars preprocessing, DuckDB persistence,
and R fitting/rendering subprocesses. Detailed contracts live in the
[specification index](../specs/README.md); this page is an architectural map.

## Components

| Component | Owning contract |
| --- | --- |
| `app.py`, `pipeline/intake_ui.py`, `pipeline/review_ui.py` | [UX](../specs/ux-spec.md) |
| `db/auth.py`, `pipeline/admin_ui.py` | [User management](../specs/user-management-spec.md) |
| `pipeline/preprocessing.py`, `pipeline/__main__.py` | [Data transformation](../specs/data-transformation-spec.md) |
| `r/analysis.R`, `r/protocol.R`, `r/inference.R` | [Statistical analysis](../specs/statistical-analysis-spec.md) |
| `pipeline/workflow.py`, `pipeline/worker.py`, `pipeline/engine.py` | [Workflow execution](../specs/workflow-execution-spec.md) |
| `pipeline/storage.py`, `db/schema.sql` | [Persistence and provenance](../specs/persistence-provenance-spec.md) |
| `pipeline/reporting.py`, workflow export | [Reporting/export](../specs/reporting-export-spec.md) |
| `pipeline/figures.py`, `r/figure.R` | [Figure generation](../specs/figure-generation-spec.md) |
| Docker, Compose, GitHub workflows | [Deployment](../specs/deployment-spec.md) |

## Workflow and authorization

Upload and start combines the first two review decisions and queues screening.
Candidate review authorizes an exact model before final inference. Results review
contains figure creation and final approval for export. Navigation only displays
evidence. The one-shot CLI is separate from the guided approval chain.

The workflow contract defines authorization and recovery; statistics defines eligibility;
persistence binds decisions to retained data, candidate checkpoints, and engine identity.
Presentation changes are tracked separately from statistical revisions.

## Statistical safeguards

The [statistical contract](../specs/statistical-analysis-spec.md) owns ML/REML separation,
family-specific inference, diagnostic eligibility, and explicit structural refits. Figures
consume saved inference and never fit models. Historical evidence retains its original method.

## Local data and deployment

The application supports authenticated researcher/admin accounts and per-user stores.
Unconfigured local shared mode is also supported unless authentication is required.
Account retention metadata does not implement automatic cleanup. Access rules and
quota limitations are documented in the user management spec.

Compose binds host loopback ports and local data/log directories. Tailscale routing,
production runner settings, and the actually served image require separate verification.
A checked-in configuration or successful build does not establish a deployed version.
Consult the deployment contract for backup, rollout, health checks, and rollback.

## Evidence

[Validation](validation.md) and [release history](release-history.md) retain dated checks
and coverage limits. They are historical evidence, not current environment assertions.
