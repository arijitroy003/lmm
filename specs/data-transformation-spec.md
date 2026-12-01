# Data transformation specification

## Purpose and status

Read this for ingestion, mappings, hierarchy, exclusions, and response scaling.
This owns the retained sample; [statistics](statistical-analysis-spec.md) owns fitting
and [persistence](persistence-provenance-spec.md) owns fingerprints and storage integrity.
Implemented source inspected: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.

## Inputs, outputs, and defaults

- Accept nonempty CSV, Parquet, XLSX, or XLS up to 200 MiB. Excel uses Calamine and
  the first worksheet. Normalize columns to lowercase snake_case; reject collisions.
- Map distinct existing columns to Animal, Section, FOV, Condition, and Response,
  or Successes/Trials. Retain source names, mappings, original bytes, and units.
- `Prepared` contains a retained frame, profile, warnings, and exclusion records.
  Canonical columns include `Animal`, `Section`, `FOV`, `Condition`, `Response`,
  `ModelResponse`, and `SourceRow`, with `Mouse`/`TX` compatibility aliases.
- Scale defaults to `unbounded`; supported declared scales are `unbounded`, `percent`,
  and `proportion`. Invalid rows default to rejection (`missing="error"`); dropping
  requires explicit `missing="drop"`.

## Implemented transformation and invariants

1. Preserve the input and normalized raw frame. Convert identifiers to stripped text;
   empty identifiers and nonfinite numeric identifiers are invalid. Numeric-looking
   categorical labels become categorical after reading. CSV type inference and numeric
   Excel cells can already have lost leading zeros before this conversion; the renderer's
   string-preservation guarantee starts with the retained identifiers, not the source formatting.
2. Cast response/count columns to numeric and identify invalid identifiers, missing or
   nonfinite responses, bounds violations, or invalid denominators. Percent bounds are
   0–100; proportion bounds are 0–1. Discrete outcomes must be nonnegative integers.
   Counts require integer `0 ≤ Successes ≤ Trials` and positive integer Trials.
3. Reject invalid rows or apply the single retained mask and persist excluded rows with
   source references and reasons. Both analysis and UI consume these same decisions.
   `SourceRow` starts at 2 as a table-row reference; it is not guaranteed to be a physical
   line number for multiline CSV or a worksheet's original formatted row position.
4. Require at least four complete rows, two animals, two conditions, repeated observations,
   and response variation. Reject duplicate Animal–Section–FOV tuples even when their
   Condition differs. Section identity is scoped to Animal, FOV identity to Animal–Section.
5. Require some repeated FOVs within sections and at least one animal with multiple
   sections. The check does not require balanced sampling or replication in every section.
   Never manufacture Section/FOV IDs to pass the nested-model requirements.
6. For successes/trials derive the response proportion; use percentage units when
   declared percent, otherwise proportion. Denominators may differ between observations.
   `ModelResponse = Response / 100` for percent and equals Response otherwise.
7. Condition labels must cover retained levels and be nonblank/unique. Default order is
   sorted string levels; explicit order follows the configured recoding. Conditions lost
   entirely through exclusions are removed consistently. These are analysis recodings;
   figure display labels are a separate presentation setting.
8. Produce schema-3 profiles: animal-by-condition counts, section/FOV sampling, retained
   condition order, mappings, scale, and boundary concentration. Design is between-animal
   when each animal has one condition, within-animal when each has multiple, mixed otherwise.

## Errors, compatibility, and gaps

- Numeric range alone never declares percent/proportion. Unbounded values in 0–100 can
  produce a warning; they do not cause normalization. Sampling summaries do not prove
  independence, identifiability of every design, or causal validity.
- Invalid-row reasons are grouped validation messages, not a separate exhaustive
  per-field diagnostic code system. Duplicate/hierarchy/design checks apply after exclusion.
- UI asks for response type. CLI retains `--outcome auto|continuous|discrete`; auto can
  classify integer measurements as counts, so declare continuous when appropriate.
  Explicit `--scale` and successes/trials determine bounded/count-denominator treatment.
- CLI aliases `--subject`/`--animal` and `--treatment`/`--condition` remain, but new analyses
  require Section/FOV. CLI is one-shot, outside UI approval and login/quota enforcement.
- Legacy three-column data is readable in historical runs; it is not valid input for new
  protocol-3 execution without actual hierarchy columns and a new revision.

## Source and verification

- Sources: [preprocessing](../pipeline/preprocessing.py), [intake](../pipeline/intake_ui.py),
  [CLI](../pipeline/__main__.py), [storage](../pipeline/storage.py).
- Tests: [formats and validation](../tests/test_pipeline.py),
  [protocol-3 mappings, counts, hierarchy, exclusions](../tests/test_protocol3.py),
  [intake controls](../tests/test_intake_ui.py).
- Verify duplicates, reused section IDs across animals, nonfinite IDs, missing fields,
  bounds, unequal denominators, whole-condition exclusions, and mapping invalidation.
  Use [synthetic fixtures](../tests/protocol3_data.py); do not modify user uploads.
