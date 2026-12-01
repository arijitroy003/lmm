# Workflow execution specification

## Purpose and status

Read this for state transitions, approval authority, attempts, workers, and recovery.
This owns permission to execute; [UX](ux-spec.md) owns controls,
[statistics](statistical-analysis-spec.md) owns eligibility, and
[persistence](persistence-provenance-spec.md) owns checksums and durable records.
Implemented source inspected: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.

## Inputs, outputs, and persisted boundaries

`Workflow.create` requires schema-3 prepared data and freezes protocol/configuration,
data/engine/revision hashes and the plan. Defaults include 600-second stage timeout
(accepted 10–7,200), seed 42, and non-additive contrasts. Bootstrap has its own timeout
(default 7,200; accepted 10–86,400 seconds). Figures have a separate presentation path.

| Current boundary | Authorization / completion | Next state |
| --- | --- | --- |
| `data_review` | Gate 1 | `plan_review` |
| `plan_review` | Gate 2; runtime available | `screening_queued` |
| `screening_queued` | Worker claim | `screening_running` |
| Successful screening | Eligible evidence | `model_review` |
| `model_review` or eligible blocked review | Explicit Section-refit request | `refit_queued` → `refit_running` |
| Completed refit with usable candidate evidence | Review appended alternative | `model_review` |
| `model_review` | Gate 3 approves exact candidate | `final_queued` → `final_running` |
| Successful final inference | Complete validated results | `results_review` |
| `results_review` | Gate 4 | `approved` |

Hard assessment failures can produce `blocked`; execution errors produce `failed`;
cancellation produces `cancelled`; worker recovery produces `interrupted` for running work.
Revisions can supersede prior work. Table success paths do not override hard validation.

## Authorization and evidence invariants

- Four gates remain persisted. Upload and start deliberately records Gates 1 and 2;
  it is not mere navigation. Later candidate and results approvals remain explicit.
  Approval checks expected state, previous gates, revision freshness, and required evidence.
- Proceed does not require reviewer signatures, identities, or rationale. Diagnostic
  warnings persist with provisional results; hard blocks cannot be waived by Proceed.
- Gate 3 records an exact candidate ID, separately from the recommendation. Its record
  binds family, formula, structure, attempt, and checkpoint checksum. Final execution
  loads that checkpoint and checks identity/provenance; it does not select the latest
  screening checkpoint by family for protocol-3 candidates.
- A Section refit records `pending_operation` with kind `refit`, source candidate, and
  reason. It appends a candidate batch and preserves original evidence. It never records
  Gate 3 implicitly. Numerical refit failure may leave old eligible candidates reviewable;
  process failure stays failed. Neither authorizes final inference.
- Completion must match the active attempt and expected running state. Late output
  after cancellation/revision is not accepted as current inference.
- Approved export rechecks all four gates and artifact integrity. Historical exports may
  be read without requiring the currently installed engine identity to equal the old one.

## Worker execution, errors, and recovery

- A worker holds a per-store `.worker.lock` for its lifetime; database access uses separate
  locks. It recovers stale running work only after acquiring the worker lock, then polls
  queued work. Claims create unique attempt directories and persist the running transition.
- R runs in a subprocess group. JSON event lines become workflow events; stderr and
  outputs remain attempt evidence. Heartbeats confirm active ownership and signal cancellation.
- Cancellation is available only for queued/running states. It records the operation;
  process shutdown uses termination then kill if needed. Closing a browser is not cancellation.
- Before bootstrap starts, the stage timeout applies. `bootstrap_started` starts the
  separate bootstrap clock; actual replicate events supply progress. Timeouts/failures
  preserve evidence without claiming requested inference completed.
- Restart marks previously running attempts/runs interrupted. Queued work can be claimed;
  interrupted work needs explicit retry. Retry accepts failed/cancelled/interrupted states,
  checks freshness and that the prior process stopped, and reuses recorded operation kind
  before legacy gate-based fallback. Blocked models require revision rather than retry.
- Candidate refits remain Candidate review; bootstrap remains Final inference; figures
  remain Results review. Presentation edits do not reset statistical gates.

## Compatibility and gaps

Legacy family-only choices/checkpoint fallback remain for historical results, not new
exact-candidate execution. CLI `run_models` is one-shot and does not implement this gate
chain. Locks are local filesystem/process coordination, not a distributed queue or HA
lease service. Restart recovery does not resume a partially completed bootstrap or
automatically retry failed analysis. Figure-attempt recovery is documented separately.

## Source and verification

- Sources: [workflow](../pipeline/workflow.py), [worker](../pipeline/worker.py),
  [engine](../pipeline/engine.py), [stage mapping](../pipeline/review_ui.py).
- Tests: [workflow](../tests/test_workflow.py), [refit/bootstrap contracts](../tests/test_protocol3.py),
  [review navigation](../tests/test_review_ui.py), [combined initial gates](../tests/test_intake_ui.py).
- Verify stale hashes, tampered checkpoints, exact alternative selection, late results,
  cancellation, exclusive workers, restart, operation-specific retries, incomplete bootstrap,
  and refit failure without lost evidence or unlocked final stages.
