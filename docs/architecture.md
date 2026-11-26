# Architecture

## Components

| Component | Responsibility |
| --- | --- |
| `app.py`, `pipeline/review_ui.py` | Six-stage Streamlit workspace, read-only navigation and evidence panels |
| `pipeline/intake_ui.py` | Named-column suggestions, explicit response type, validation feedback and user-triggered Start |
| `pipeline/preprocessing.py` | Polars ingestion, hierarchy validation, retained/excluded source-row decisions and sampling profiles |
| `pipeline/storage.py`, `db/schema.sql` | DuckDB persistence and additive schema migrations |
| `pipeline/workflow.py` | Immutable revisions, checksum-bound approvals, exact candidates, retries and exports |
| `pipeline/worker.py`, `pipeline/engine.py` | Exclusive worker, subprocess execution, heartbeat, cancellation and engine provenance |
| `r/analysis.R`, `r/protocol.R`, `r/inference.R` | Candidate fits, diagnostics, ML/REML separation and family-specific inference |
| `pipeline/figures.py`, `r/figure.R` | Persisted-result figure rendering and immutable figure versions |
| `pipeline/reporting.py` | Readable p-value display without rounding numeric exports |
| `pipeline/__main__.py` | One-shot CLI; separate from the gated UI approval chain |

## Workflow and authorization

New UI analyses follow:

1. Upload a file, confirm the response type and resolve any unknown mappings.
2. **Upload and start** saves an immutable revision, accepts the validated data
   and displayed plan, records Gates 1 and 2, and queues candidate screening.
3. **Candidate review** requires an explicit model choice/Proceed before final
   inference. Removing Section is a separate explicit refit action here.
4. **Results review** includes figures and requires Proceed before export.

Uploading a file, opening a saved revision or navigating to completed stages
never authorizes execution. Historical revisions paused at data or plan review
retain their separate Proceed controls. Bootstrap runs within Final inference;
figures remain within Results review. No seventh stage is added.

## Statistical safeguards

The default formula is `Response ~ Condition + (1 | Animal/Section)`. Data must
identify Animal, Section, FOV, Condition and Response, or successes/trials.
Section identity is scoped to Animal, and each Animal–Section–FOV observation
must be unique. Missing hierarchy is not invented. Bounds and denominators are
validated, and exclusions require an explicit drop policy.

Gaussian candidates are screened under ML and finalized under REML. Gaussian
omnibus inference uses the lmerTest Type III F-test with Satterthwaite degrees
of freedom. GLMM inference compares full and null models on identical retained
observations. Optional null parametric bootstrap remains incomplete if requested
replicates fail or execution stops. Final fitting never silently changes the
approved random-effect structure.

Candidate IDs bind family, formula, structure, attempt and checkpoint checksum.
Figure versions reference saved results and never refit models. Presentation
code is kept outside the statistical engine fingerprint.

## Local data and deployment

Only the local host can access the Compose port by default. The application is
not an authenticated multi-user service. `data_store/` and `logs/` are local
bind mounts and are excluded from Git, along with uploaded datasets, exports,
credentials and local agent state. The repository includes synthetic Protocol 3
fixtures and the source specifications.

Back up the complete data store with the application stopped. Before replacing
the image, wait for active analyses to finish, retain the existing image and
matching data backup, and verify HTTP/container health and saved evidence after
restart. A rebuilt image can resolve different Python/R package versions; do not
assume an unchanged engine fingerprint merely because the source is unchanged.
