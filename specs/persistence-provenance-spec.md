# Persistence and provenance specification

## Purpose and status

Read this for durable schemas, revisions, fingerprints, artifacts, and historical reads.
This owns integrity/storage; [workflow](workflow-execution-spec.md) owns transitions,
[user management](user-management-spec.md) owns tenant selection, and
[reporting](reporting-export-spec.md) owns bundle contents.
Implemented source inspected: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.

## Inputs, outputs, and storage responsibilities

Paths below are relative to the selected store: the shared base in local shared mode,
or `users/<username>/` under that base in authenticated mode.

| Location / tables | Responsibility |
| --- | --- |
| `data.duckdb` | Upload metadata, measurement facts, model results, jobs, workflow state |
| `uploads/<id>/` | `original.bin`, raw/processed Parquet, exclusions JSON |
| `runs/<run_id>/<attempt_id>/` | R input/config, result JSON, model checkpoints, diagnostics/logs |
| `figures/<run_id>/<figure_id>/` | Figure inputs, PNG/PDF, manifest and renderer log |
| `workflow_runs`, `workflow_approvals` | Frozen revision/config, current state/results and unique gate records |
| `workflow_attempts`, `workflow_events`, `workflow_artifacts` | Attempts/heartbeats, events, paths/hashes/sizes |
| `workflow_model_choices`, `workflow_candidates`, `workflow_candidate_batches` | Approved vs recommended choice, exact checkpoints, appended refits |
| `workflow_figures`, `workflow_figure_attempts` | Successful immutable figure records and separate render attempts |

Store initialization executes additive schema creation/alteration. Existing identifiers
and legacy Mouse/TX measurement columns remain; hierarchy/count fields are added rather
than destructive renaming. Configuration/result JSON carries schema version 3 and protocol
`rg-3` for new runs. Auth/governance/audit JSON files live separately at the base-store level.

## Hashing and evidence invariants

- Canonical JSON digests bind configuration and provenance; file digests use SHA-256.
  Data identity includes the original upload checksum and subject/treatment/response,
  Section/FOV, successes/trials, scale, labels/order, outcome, and missing-row policy.
  Changing these mapping/recoding inputs invalidates carried data approval.
- Revisions bind data, frozen configuration and engine identity, including the processed
  snapshot checksum. New revisions supersede old work without rewriting its evidence.
  Only Gate 1 can carry forward, when data and engine hashes match; later gates reset.
- Freshness checks compare the supplied revision hash to the stored revision, check
  current engine identity, and verify original/raw/processed/exclusion files before
  execution or approval. They do not independently rehash every database JSON field.
  Persisted artifact paths/checksums are verified
  before accepting decisions and exports. A missing or altered file is an error, not a
  reason to silently regenerate evidence under an existing approval.
- Statistical engine identity combines runtime/package information with source hashes of
  `r/analysis.R`, `r/protocol.R`, `r/inference.R`, `pipeline/preprocessing.py`,
  `pipeline/engine.py`, `pipeline/workflow.py`, and `pipeline/worker.py`.
  It is cached in-process; source changes require care when comparing a running process.
- UI, reporting, and renderer source are outside that statistical fingerprint. Figure
  manifests separately hash `r/figure.R` and `pipeline/figures.py`, settings, result identity,
  and artifacts. Presentation changes preserve statistical approvals.
- Saved figures validate against their saved result/file checksums; a newer renderer
  does not retroactively invalidate or rewrite an older valid figure. New rendering creates
  a new immutable version. Full figure metadata/limits belong to the [figure spec](figure-generation-spec.md).

## Transactions, failures, and compatibility

- Database operations use an in-process lock plus Unix file locking. Worker ownership
  uses its own lifetime lock. These are not multi-host distributed database guarantees.
- Upload files are written before the database transaction. Artifact directories and DB
  rows are not one atomic filesystem/database transaction; failed operations can leave
  partial directories. Preserve diagnosis rather than claiming automatic garbage collection.
- Historical results use compatibility paths for Mouse/TX, older ANOVA fields, and
  family-only choices. Original methods and provenance remain authoritative. New protocol-3
  execution requires a new revision; reading old evidence does not silently upgrade it.
- Additive migration preserves stored rows but is not a universal backward-compatible
  downgrade promise. Back up the complete store consistently; see [deployment](deployment-spec.md).
- Checksums detect changes; they are not signatures, encryption, a tamper-proof audit,
  or proof of scientific correctness. Retention cleanup is not implemented.
- The one-shot CLI persists jobs/results through its own path and has different provenance
  fields; do not claim it produced the complete gated workflow manifest.

## Source and verification

- Sources: [schema](../db/schema.sql), [store](../pipeline/storage.py),
  [workflow](../pipeline/workflow.py), [engine identity](../pipeline/engine.py),
  [figure persistence](../pipeline/figures.py).
- Tests: [storage transactions](../tests/test_pipeline.py),
  [additive migration](../tests/test_protocol.py), [hash and artifact integrity](../tests/test_workflow.py),
  [mapping/figure isolation](../tests/test_protocol3.py).
- Verify old-row preservation, Section/FOV/denominator changes resetting data approval,
  tampered files blocking approval/export, exact checkpoint hashes, stale engine claims,
  and figure-only changes preserving approvals. Use isolated temporary stores.
