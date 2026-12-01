# Project specifications

These are the canonical detailed contracts for the workbench. Start with the relevant
row, inspect its source entrypoints, and read related specs only when the task crosses
their boundaries. [README](../README.md) is the usage guide; [docs](../docs/README.md)
retains protocol source documents and historical validation. [AGENTS.md](../AGENTS.md)
routes implementation and verification work.

## Read this when…

| Specification | Read when changing… | Main entrypoints | Relevant tests |
| --- | --- | --- | --- |
| [User management](user-management-spec.md) | Login, permissions, accounts, quotas, maintenance, retention | [auth](../db/auth.py), [admin UI](../pipeline/admin_ui.py) | [auth/RBAC](../tests/test_auth.py) |
| [Deployment](deployment-spec.md) | Native/Docker runtime, environment, releases, Tailscale, rollback | [Compose](../compose.yml), [Dockerfile](../Dockerfile), [workflows](../.github/workflows/) | [CI definition](../.github/workflows/ci.yml), isolated HTTP/browser checks |
| [UX](ux-spec.md) | Upload/start, navigation, evidence panels, spacing, admin screens | [app](../app.py), [review UI](../pipeline/review_ui.py), [intake](../pipeline/intake_ui.py) | [review](../tests/test_review_ui.py), [intake](../tests/test_intake_ui.py) |
| [Data transformation](data-transformation-spec.md) | Input formats, mappings, hierarchy, validation, exclusions, scales | [preprocessing](../pipeline/preprocessing.py), [CLI](../pipeline/__main__.py) | [pipeline](../tests/test_pipeline.py), [protocol 3](../tests/test_protocol3.py) |
| [Statistical analysis](statistical-analysis-spec.md) | Families, diagnostics, recommendations, refit criteria, inference | [analysis](../r/analysis.R), [protocol](../r/protocol.R), [inference](../r/inference.R) | [protocol](../tests/test_protocol.py), [direct R](../tests/test_inference.R) |
| [Workflow execution](workflow-execution-spec.md) | Gates, claims, exact candidates, refits, cancellation/retries | [workflow](../pipeline/workflow.py), [worker](../pipeline/worker.py), [engine](../pipeline/engine.py) | [workflow](../tests/test_workflow.py), [protocol 3](../tests/test_protocol3.py) |
| [Persistence/provenance](persistence-provenance-spec.md) | Schema, migrations, hashes, evidence, historical compatibility | [store](../pipeline/storage.py), [schema](../db/schema.sql), [engine](../pipeline/engine.py) | [storage](../tests/test_pipeline.py), [migration](../tests/test_protocol.py) |
| [Reporting/export](reporting-export-spec.md) | Tables, precision, methods text, provisional/approved bundles | [reporting](../pipeline/reporting.py), [workflow export](../pipeline/workflow.py) | [reporting](../tests/test_reporting.py), [workflow](../tests/test_workflow.py) |
| [Figure generation](figure-generation-spec.md) | Plot layers, deterministic layout, annotations, figure versions | [figures](../pipeline/figures.py), [renderer](../r/figure.R) | [renderer](../tests/test_figure_renderer.py), [protocol 3](../tests/test_protocol3.py) |

## Status and ownership

Unless a spec records a newer change, these contracts describe code inspected at
`171896afac3227f5c80b0f23c62c8cf8b787a9a1`. The deployment spec additionally covers
automatic staging after successful main-push CI.
That revision is the application baseline before these documentation-only commits;
it is not a claim that the same version is running locally or in production.
Each spec separates implemented contracts, gaps, and runtime verification limits.
Test references identify coverage to inspect/run when relevant, not a fresh test result.

Keep each rule in one owner. For example, UX owns the candidate selection interaction,
workflow owns authorization to execute, statistics owns candidate eligibility, persistence
owns checkpoint integrity, and reporting owns exported representation. Related specs
cross-link those contracts instead of defining competing versions.

For end-to-end changes, follow transformation → statistics → workflow → UX → figures →
reporting, checking persistence across the boundaries. Authentication wraps the selected
workspace, while deployment determines which code and dependencies actually serve it.

## Requirements, evidence, and discrepancies

[Protocol 3](../docs/RG_LMM_Protocol_3.docx) and the
[figure source document](../docs/script_violin_bar_chart.docx) remain source requirements.
Accepted user decisions, inspected code, tests, and historical reports may differ. Record
the discrepancy and its scope; do not silently describe a desired feature as implemented.

Examples of explicit gaps: retention has no automatic cleanup, quotas are creation-time
UI checks, production release automation has no drain/backup/rollback orchestration, and CI's Docker
build is separate from real-R integration execution. Current runtime configuration is
unverified unless checked for the task. Dated [validation](../docs/validation.md) stays intact.

When behavior changes, update its owning spec and cross-links, record the new inspected
revision/evidence, and preserve historical provenance. Documentation-only work requires
link/source/command checks, not rerunning statistical analyses or deploying the app.
