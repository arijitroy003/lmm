# Validation

## Specification organization: 1 December 2026 (Asia/Kolkata)

The documentation contracts were inspected against source revision
`171896afac3227f5c80b0f23c62c8cf8b787a9a1`, before the documentation-only commits.
The [specification index](../specs/README.md) now routes nine domain contracts, and
[AGENTS.md](../AGENTS.md) provides development and delivery guidance.

Verification covered relative links/heading anchors, Markdown fences/whitespace,
named test references, source entrypoints, commands, ownership across the analysis
flow, and the documentation-only diff. Existing protocol and historical release
documents were retained. No statistical analyses, application tests, builds, restarts,
or deployments were performed for this documentation update. The results below remain
dated evidence from earlier work, not fresh validation of the current runtime.

## Figure preview fix: 1 December 2026 (Asia/Kolkata)

The complete current suite passed **133 container tests, zero failures** in
190.54 seconds with real R enabled. Current source was mounted read-only into
the existing R-enabled container image; this was not a production deployment.

A live Tailscale UI run with the S100B percentage workbook exercised upload,
column mapping, Gaussian/beta screening, exact-candidate approval, Gaussian
REML final inference, and export approval. It retained all 115 observations
across 8 animals and 35 sections. Preview generation reproduced
`scale_color_manual(): Continuous value supplied to a discrete scale` for
condition labels `0` and `1`. The statistical results remained accessible.
The browser download event timed out, so ZIP download contents were not verified
in this pass.

The renderer now reads Animal and Condition as character identifiers and
preserves literal `NA` labels. Regression cases cover numeric labels, leading
zeros, boolean-like labels, NA-like labels, ordinary text, and four groups.
They check group positions, colors, violin groups, identifier preservation,
and successful PNG/PDF output. All six cases failed before the fix and passed
afterward. Existing figure/version/export tests also passed.

The fixed renderer successfully rendered both a previously failed saved input
and the S100B observations with the exact final estimates transcribed from the
live results table. No statistical model was refitted for either rendering.
The latter is a local reconstruction, not a figure saved by the hosted app.
Evidence remains in the ignored `logs/figure-preview-fix-20261201/` directory.
Hosted preview verification after deployment remains outstanding.

The local running app was subsequently patched and a failed saved run
successfully generated a new PNG/PDF figure version through the UI. Database
comparison confirmed unchanged model results, fit attempts, and approvals.

Figure p-value labels now use two decimal places (for example, `p = 0.77`
and `p = 0.01`). Values that would round to `0.00` display as `p < 0.01`.
This applies to omnibus and pairwise figure annotations only; tables and
numeric exports retain their existing precision rules. The follow-up passed
37 targeted rendering, figure/version/export, and reporting tests. Existing
immutable figures retain their labels; Generate preview creates a new version.

## Upload and start validation: 26 November 2026 (Asia/Kolkata)

The Upload and start release passed **115 container tests, zero failures** in
202.54 seconds, including real R integration tests. Sixteen focused UI/gate
tests also passed. Two older UI tests were updated to expect the new Start
button while retaining candidate/export approval assertions; the complete suite
was rerun successfully afterward.

An isolated Chrome workflow exercised:

- Missing mapping and invalid nested-hierarchy rejection before Start.
- Named-column mapping and single-click transition into real candidate fitting.
- Explicit candidate and final-export approvals.
- Read-only completed-stage navigation and refresh restoration.
- Figure generation and approved ZIP export with matching checksums.
- Desktop and mobile upload layouts.

The persisted run had exactly four approval records and two completed fit
attempts. The selected Gaussian final model used REML. The live deployment
passed Docker/HTTP health checks and a browser upload smoke check. Nine saved
revisions and 167 evidence files were unchanged by deployment.

This UI-only release preserved the statistical engine fingerprint:

```
413a6ca59116fabc8426ec965cc720a56643311bc8da976ad125bd6492375872
```

Tested/deployed local image:

```
sha256:32af0786d5df0978edea93970c4e9d7735ca84d0514e1393ed431b1860f855db
```

These are historical local verification results, not GitHub Actions results or
a guarantee that a future dependency resolution yields the same image. The
image has not been published to a registry.

## Earlier Protocol 3 E2E coverage

Three browser-driven analyses covered two-condition Gaussian, four-condition
Gamma GLMM with all six pairwise figure brackets, and explicit Section removal.
Those workflows tested invalid-row handling, figure-only regeneration,
downloads, refresh, mobile layout, and exact numeric exports.

One timing issue was observed: clicking download immediately after changing a
saved figure selection could retrieve the previous version before Streamlit
finished rerendering. After rendering completed, the selected figure ID and PDF
matched. The Upload and start change does not address this separate issue.

Bootstrap-enabled UI runs, other-family UI flows, and cancellation/restart were
not included in that browser pass; automated statistical and workflow tests
provide separate coverage. Do not conflate browser and automated-test coverage.

## Reproduce

```sh
pip install -e '.[test]'
python -m pytest -q
# Full R-enabled container environment:
make test-container
```

R integration tests skip if R is absent. Partial R dependency installations
cause explicit failures. For a clean checkout, start with `make run`; see the
main README for native installation and package requirements.

Detailed logs, screenshots, data snapshots and backups remain local under
`logs/upload-start-20261126/` and `logs/ui-e2e-20261126-full/`. They are deliberately
excluded from the repository because they can contain uploaded data, absolute
local paths and saved analysis evidence.
