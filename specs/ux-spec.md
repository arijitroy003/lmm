# UX specification

## Purpose and status

Read this for upload, guided review, navigation, evidence presentation, and admin screens.
This owns interactions; [workflow execution](workflow-execution-spec.md) owns authorization
and [statistics](statistical-analysis-spec.md) owns model eligibility.
Implemented source inspected: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.
Browser appearance on another deployment must be verified there.

## Inputs, outputs, and defaults

- Input is an uploaded file, explicit response type, resolved mappings, and optional
  analysis settings. Named-column suggestions require an unambiguous match; column
  position is not a fallback for unknown mappings.
- **Upload and start** presents validated data and the default model plan, saves a
  revision, records the initial two decisions, and starts screening. Uploading a file
  alone does not run a model. The user still approves the candidate and final results.
- Six stages remain: Data review → Model plan → Screening → Candidate review →
  Final inference → Results review. No refit, bootstrap, or figure stage is added.
- The context header, stage rail, focused evidence panels, and Compact/Comfortable
  display preference frame the workspace. Spacing is presentation-only state.

## Implemented interactions and invariants

- Invalid data blocks Start with actionable mapping/hierarchy feedback. Exclusions
  come from preprocessing; the UI must not calculate a different retained sample.
  Near-percentage numeric ranges prompt explicit scale confirmation, not automatic recoding.
- Completed stages are readable; future stages are locked. **Return to current stage**
  restores the active view. Navigation never approves a gate or queues work.
- Saved approvals and persisted execution state determine restoration and advancement.
  Refreshing, changing spacing, or viewing an earlier stage does not repeat approvals.
  Historical runs paused at data/plan review retain individual Proceed controls.
- Candidate review displays the recommendation and eligible exact alternatives with
  numerical, diagnostic, and random-effect evidence. **Refit without section** is an
  explicit action within this stage. Failure leaves earlier evidence available and
  does not unlock final inference automatically.
- Final inference displays events, heartbeat, elapsed execution, logs, cancellation,
  timeout/retry information, and bootstrap replicate progress when available. Overall
  progress represents completed workflow stages, not invented compute percentages.
- Results review presents omnibus inference, EMMs, applicable pairwise tables, methods,
  hierarchical sample sizes, and a figure builder. Figure settings use **Generate preview**;
  final approval enables export. See [figures](figure-generation-spec.md) for its controls.
- Warnings and provisional status remain visible; Proceed requires no handwritten
  signature, reviewer identity, or rationale. Warnings are not silently converted to success.
- Context HTML escapes uploaded text. Responsive styling and stable navigation keys
  preserve the workspace across viewport and rerun changes.
- Configured authentication shows login and sign-out. Admin-role users can open the
  Admin Portal for account/governance operations; researchers cannot. Exact access
  semantics and limitations belong to [user management](user-management-spec.md).
- `[client] toolbarMode = "viewer"` hides Streamlit Deploy, Rerun, and Clear cache
  developer controls while retaining the viewer menu and analysis controls.

## Errors, compatibility, and gaps

- A blocked model requires revision; failed/interrupted execution offers operation-aware
  retry. Evidence and logs remain readable. Incomplete requested bootstrap stays in
  Final inference rather than appearing as completed Results review.
- Historical Mouse/TX and older result contracts render through compatibility paths;
  new execution requires a protocol-3 revision. This does not upgrade historical provenance.
- Streamlit AppTest coverage is not a browser layout, accessibility, or deployment audit.
  Desktop/mobile checks are separate. The documented saved-figure switching/download
  timing limitation remains in [historical validation](../docs/validation.md).

## Source and verification

- Sources: [app](../app.py), [intake helpers](../pipeline/intake_ui.py),
  [review state and styling](../pipeline/review_ui.py), [admin UI](../pipeline/admin_ui.py),
  [Streamlit config](../.streamlit/config.toml).
- Tests: [intake](../tests/test_intake_ui.py), [review](../tests/test_review_ui.py),
  [auth](../tests/test_auth.py), and refit/navigation cases in [protocol 3](../tests/test_protocol3.py).
- Verify upload/start records only the initial decisions, future stages stay locked,
  earlier navigation is read-only, refresh preserves approvals, and failed refits remain
  in Candidate review. For visual changes, inspect desktop/mobile spacing, escaping,
  toolbar, preview, and downloads using synthetic data on the served version.
