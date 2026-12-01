# Reporting and export specification

## Purpose and status

Read this for result presentation, methods text, precision, and approved bundles.
This owns tables and exports; [statistics](statistical-analysis-spec.md) owns inference,
[figures](figure-generation-spec.md) owns plot content/annotations, and
[persistence](persistence-provenance-spec.md) owns checksum mechanisms.
Implemented source inspected: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.

## Inputs, outputs, and defaults

Inputs are saved screening/final results, approved candidate, configuration/profile,
decisions, diagnostics, and optionally a selected successful figure version. Outputs
are result panels, readable companion tables, methods text, and an approved ZIP.
Numeric JSON/CSV remain unrounded. Display formatting must not mutate stored values.

## Presentation and precision contracts

- Protocol-3 results show the primary Condition test and method, EMMs with uncertainty,
  applicable pairwise tests, diagnostic warnings, model summaries, and sample sizes.
  `anova` is a compatibility alias, not evidence that every family used an ANOVA F-test.
- Table p-values from `0.0001` through `1` display their full stored numeric value;
  smaller valid p-values display `<0.0001`. Missing values display an em dash; invalid
  nonfinite/out-of-range/non-numeric values display `Invalid` rather than a fabricated p-value.
  The formatter targets recognized p-value columns, not all numeric values.
- Figure annotations use the separate **two-decimal** policy in the
  [figure specification](figure-generation-spec.md#p-values-and-comparison-brackets).
  Neither policy changes significance decisions, raw numeric exports, or model results.
- Two-condition pairwise output can be empty and is not an export failure. Larger
  designs require complete adjusted pairs. Ratio/odds-ratio fields must not be relabelled
  additive differences. The inference spec owns their meanings and adjustments.
- Methods text derives from actual family, formula, estimation method, primary test,
  scale/units, zero-random-effect EMM interpretation, diagnostics, per-condition animals,
  total sections/FOVs, design, Section-refit reason, and completed bootstrap settings.
  It distinguishes GLMM pairwise tests from bootstrapped omnibus inference.
- Provisional warnings survive review and export. Approving results does not erase
  diagnostic caveats or transform a numerical block into a valid result.

## Approved export and recovery

- Export requires `approved`, all four gates, matching revision identity, and intact
  analysis artifacts. Historical export can retain original engine provenance without
  requiring the currently installed engine to match. Figures are optional, not a fifth gate.
- The ZIP includes a manifest, configuration, decisions/provenance, screening/final JSON,
  nonempty numeric result tables and readable companion CSVs, review summaries, model
  summaries, methods text, and diagnostic image artifacts. Empty pairwise tables are
  omitted for legitimate two-condition results.
- Diagnostics include supported PNG/PDF artifacts. When a figure version is selected,
  verify its association with the current saved result and its file checksums, then include
  the publication PNG/PDF and figure manifest/settings provenance. Separate figure
  downloads become available after Gate 4.
- A missing/tampered artifact or stale figure-result association blocks use of that
  artifact; it must not silently substitute an older preview. A render failure leaves
  statistical evidence accessible and permits an explicit new figure attempt.
- Selecting or generating another valid figure version changes presentation/export
  selection without creating a statistical revision or resetting statistical approvals.

## Compatibility and gaps

Historical results remain readable with their original method metadata and fields;
do not infer a test or precision that was never saved. The CLI JSON output is not an
approved UI bundle. Human-readable CSVs intentionally contain string p-values and are
not substitutes for the numeric analysis tables. Methods text is an implementation-based
draft, not a complete scientific manuscript or a causal-design certification.
Saved-figure selection/download timing has a documented historical UI limitation;
verify the selected preview before downloading (see [validation](../docs/validation.md)).

## Source and verification

- Sources: [formatters](../pipeline/reporting.py), [bundle construction](../pipeline/workflow.py),
  [methods/result production](../r/inference.R), [result UI](../app.py).
- Tests: [precision](../tests/test_reporting.py), [exports](../tests/test_workflow.py),
  [two-group/figure contracts](../tests/test_protocol3.py), [R serialization](../tests/test_reporting.R).
- Verify full-precision roundtrips, threshold/invalid formatting, legitimate absent
  pairwise CSV, provisional warnings, selected-figure checksums, and explicit method
  labels. Documentation-only edits do not require rerunning statistical inference.
