# Figure generation specification

- Version: 1.1
- Updated: 1 December 2026
- Status: Documents the implemented behavior, including two-decimal figure p-values.
- Inspected source revision: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.

## Purpose and implementation boundaries

Read this when changing plot layers, layout, labels, settings, or renderer artifacts.
This owns the figure algorithm. [Reporting/export](reporting-export-spec.md) owns the
approved bundle and table precision; [persistence](persistence-provenance-spec.md) owns
statistical revision integrity; [UX](ux-spec.md) owns the surrounding review interaction.

Create a publication figure from retained observations and persisted final-model
results. Figure generation is a presentation operation within Results review.
It never fits a model, selects a family, changes the random-effect structure,
or substitutes a raw-data significance test for the saved inference.

Implementation:

- [Python preparation, validation, persistence, and UI](../pipeline/figures.py)
- [R/ggplot2 renderer](../r/figure.R)
- [Approved bundle export](../pipeline/workflow.py)
- [Protocol 3](../docs/RG_LMM_Protocol_3.docx)
- [Original figure requirements](../docs/script_violin_bar_chart.docx)

The Python service builds `spec.json` and `observations.csv`. R consumes those
files and writes the PNG and PDF. Presentation changes create new figure
versions without changing statistical results or resetting approval gates.

## Inputs

### Retained observations

Use the analysis upload's `processed.parquet`, after preprocessing exclusions.
The renderer receives only these columns:

| Column | Meaning |
| --- | --- |
| `Animal` | Animal identifier, preserved as text |
| `Condition` | Retained analysis condition identifier after configured recoding, preserved as text |
| `Response` | Numeric response on the declared presentation scale |

Section and FOV identifiers have already been validated by preprocessing.
Plotting does not repeat hierarchy validation or remove additional rows.
Numeric-looking identifiers such as `0`, `1`, and `01`, boolean-like identifiers,
and literal `NA` strings must retain their identity across the CSV boundary.
R explicitly reads Animal/Condition as character columns and disables NA-string
conversion. User-supplied display labels do not replace these identifiers.

### Persisted results

The final result supplies:

- `condition_levels`: the complete condition identifiers; supported analyses
  have at least two conditions.
- `emmeans`: one estimate per condition, containing `Condition`, `estimate`,
  and `SE`.
- `primary_test.p_value`: the saved primary omnibus Condition p-value.
- `pairwise`, when there are more than two conditions: `group1`, `group2`,
  `p.value`, and `adjustment = "tukey"` for every unordered condition pair.

Response values, EMM estimates, and SEs must already be on the same declared
scale. For a percentage analysis, all three are in percentage units. Plotting
does not infer units from the data range or apply an additional inverse link.

### Presentation settings

| Setting | Behavior |
| --- | --- |
| `x_title` | X-axis title; default `Condition` |
| `y_title` | Y-axis title; UI defaults to response name and configured units |
| `order` | Every condition exactly once; default persisted condition order |
| `labels` | Nonblank displayed label for each condition; multiline supported |
| `colors` | Six-digit hexadecimal color for each condition |
| `ymax` | Optional finite upper limit; blank means automatic |

Default colors are blue `#1F6FB4` and red `#E03A32`, repeated for additional
conditions unless the user chooses other colors. The plot has no separate
color legend; group labels appear on the x-axis. Saved figure settings seed
the form when revisiting a figure.

## Statistical content of each layer

| Layer | Source and calculation |
| --- | --- |
| Outline violin | All retained FOV responses within a condition |
| Hollow circles | One arithmetic response mean per Animal–Condition pair |
| Outline bar | Persisted final-model EMM for that condition |
| Capped error bar | EMM minus SE through EMM plus SE |

For animal `a` and condition `c`, the circle's vertical coordinate is:

```text
animal_mean[a, c] = sum(Response for retained FOVs in a, c) / number_of_those_FOVs
```

Each FOV has equal weight within that mean. The implementation does not first
average sections equally. The means are sorted by Condition and Animal before
rendering. An animal observed in multiple conditions contributes one circle
to each of those conditions. Circles can overlap.

The violin uses ggplot2's density estimate through `geom_violin`, with
`trim = TRUE`. Its vertical extent is trimmed to the observed response range.
Bandwidth, kernel, and density scaling use the installed ggplot2 defaults;
they are not independently configured by the application. Conditions with
fewer than two distinct retained response values have their violin omitted,
with an explanatory message. Their animal means and EMMs remain visible.

Bar heights are model estimates, not raw group averages. Error bars represent
one standard error, not a 95% confidence interval or between-animal SD.

## P-values and comparison brackets

For two conditions, render one bracket with the saved primary omnibus p-value.
No pairwise result is required. For more than two conditions, render every
saved Tukey-adjusted pairwise comparison, including nonsignificant comparisons,
and show the primary omnibus p-value separately in the subtitle.

With `k` conditions, require exactly `k * (k - 1) / 2` distinct unordered
pairwise comparisons. Missing, duplicated, or non-Tukey comparisons fail
validation. Brackets follow persisted pairwise order; changing display order
changes their horizontal positions, not their statistical identities.

The plotting service does not choose the test method. It uses whichever
primary test completed in the final results, including a requested completed
bootstrap when applicable.

Figure labels follow this exact formatting rule:

```python
rounded = f"{float(p):.2f}"
label = "p < 0.01" if rounded == "0.00" else "p = " + rounded
```

Examples:

| Stored p-value | Figure annotation |
| --- | --- |
| `0.7721748961996916` | `p = 0.77` |
| `0.0068` | `p = 0.01` |
| `0.0049` | `p < 0.01` |
| `0.00001` | `p < 0.01` |
| `0` | `p < 0.01` |
| `0.1` | `p = 0.10` |
| `1` | `p = 1.00` |

Formatting uses Python's fixed-point floating-point formatting; no statistical
threshold decisions use rounded values. The shared p-value validator identifies
missing and invalid values; the figure formatter preserves these as `p = —`
and `p = Invalid` instead of fabricating a number. Completed analysis results
are expected to contain valid tests.

This rule applies only to figure annotations. Analysis tables use the
[reporting precision policy](reporting-export-spec.md#presentation-and-precision-contracts);
numeric JSON/CSV exports remain unrounded.

## Deterministic layout

Let `i` be a condition's one-based position in the requested order.

| Element | Placement and appearance |
| --- | --- |
| Violin | Center `i - 0.22`; width `0.38`; white fill; colored outline |
| Animal circle | Center `i - 0.22`; white fill; colored outline; shape 21 |
| Circle jitter | Horizontal width `0.035`, vertical height `0`, seed `42` |
| EMM bar | Center `i + 0.22`; width `0.28`; white fill; colored outline |
| SE caps | Width `0.12`; same color as the condition |
| Group tick | Center `i`; user-supplied displayed label |

Use a white background, `theme_classic(base_size = 12)`, black bottom/left
axes and black tick text. Violin/bar/error outlines use linewidth `0.75`;
circles use size `2.6` and stroke `0.8`. Brackets use linewidth `0.6` and
annotation text size `3`. Plot margins are 12 points on each side.

Derive vertical geometry as follows:

```text
extent = all retained responses plus every (EMM - SE) and (EMM + SE)
bottom = min(0, min(extent))
top = max(extent)
span = max(top - bottom, abs(top) * 0.1, 0.001)
step = span * 0.13
base = top + step * 0.55
bracket_y[j] = base + j * step                 # j starts at 1
automatic_upper = max(bracket_y) + step
```

Each bracket spans from the lower-positioned group minus `0.22` to the
higher-positioned group plus `0.22`. End caps extend downward by `0.2 * step`;
the label sits at the midpoint and `0.27 * step` above the bracket.

Reject a requested `ymax` that hides observations or EMM error bars in Python.
R additionally rejects a limit below `automatic_upper`, preserving brackets
and annotation headroom. An accepted limit replaces `automatic_upper`.
The horizontal viewing range is `0.35` through `k + 0.65`.

## Canvas size

Dimensions are in inches, with a minimum of 3.6 by 3.6. Let `b` be the bracket
count, `L` the longest line in any displayed group label, `P` the longest
bracket annotation, and `N` the largest number of newline characters in a
displayed group label:

```text
width = max(3.6, k * 1.4, L * 0.09, P * 0.065, len(x_title) * 0.08)
height = max(3.6,
             3.3 + b * 0.28 + N * 0.18,
             longest_line_length(y_title) * 0.08)
```

These are sizing heuristics, not font-metric collision detection. Very unusual
labels should still be inspected in the generated preview.

## Execution, persistence, and export

1. Require run status `results_review` or `approved`, with completed final
   inference. Verify analysis artifacts and the retained parquet checksum.
2. Validate presentation settings and construct the layer data and layout spec.
3. Allocate a new UUID figure directory under `figures/<run_id>/<figure_id>/`.
4. Write `spec.json` and `observations.csv`.
5. Invoke `Rscript r/figure.R <directory>` with a 120-second timeout.
6. Save `figure.png` at 300 dpi and `figure.pdf` with the Cairo PDF device.
   Both use the computed inch dimensions and a white background. The PNG is
   also the UI preview; there is no separate preview image file.
7. Save renderer stderr to `renderer.log` when the subprocess returns.
8. Hash PNG, PDF, spec, and observation files with SHA-256. Write
   `manifest.json` and register the successful figure in `workflow_figures`.

The manifest records figure/run IDs, statistical revision hash, final-result
checksum, settings, timestamp, artifact checksums, omitted violins, layer
description, DPI, and a renderer checksum over `r/figure.R` followed by
`pipeline/figures.py` bytes. It does not capture every dependency/font version.

Before displaying or exporting a saved figure, verify that it belongs to the
current final result and that every checksummed file is present and unchanged.
After Gate 4 approval, offer PNG/PDF downloads and include the selected figure
version in the approved analysis bundle. Changing settings alone does not
alter a saved figure; Generate preview creates a new version.

Figure attempts are recorded separately as running, completed, or failed.
A failed attempt must not register a new successful figure or change model
results. Partial attempt files can remain for diagnosis. The UI shows the
failure and allows retry; earlier versions remain explicitly selectable.
An interrupted attempt can remain recorded as running and is surfaced as
incomplete on return. There is no automatic model refit or figure retry.

## Reproducibility guarantees and limits

The same ordered input data, persisted estimates/tests, settings, renderer,
library versions, and fonts reproduce the same statistical content and visual
layout. Seed 42 fixes point jitter; figure generation has no simulation step.
Polars sorts the animal means, and condition order is explicit.

New UUIDs and timestamps deliberately differ. PDF metadata and environment
differences may also change file bytes. Deterministic visual generation does
not imply byte-identical artifacts across versions or environments. File
checksums verify each saved artifact's integrity, not cross-run equivalence.

### Compatibility and known gaps

Earlier immutable figures keep their original labels and renderer provenance.
Generate preview creates a new version; reading an old figure does not upgrade it.
Historical browser validation is dated evidence, not proof of the current hosted
renderer. Automatic font-metric collision avoidance, complete dependency/font
capture, and automatic recovery of interrupted render attempts are not implemented.

## Verification coverage

- [Python figure and workflow tests](../tests/test_protocol3.py): animal means,
  all pairwise brackets, limits/order validation, figure versioning/export,
  and two-decimal annotations without changing persisted p-values.
- [Renderer regression cases](../tests/test_figure_renderer.py) and
  [R layer assertions](../tests/test_figure_renderer.R): categorical identity
  across numeric, leading-zero, boolean-like, NA-like, text, and four-group
  labels; correct positions/colors/group counts; PNG/PDF creation.
- [Reporting tests](../tests/test_reporting.py): existing table/export precision.
- [Validation record](../docs/validation.md): test results and local/live UI
  checks, including their deployment and coverage limits.

Documentation changes do not require refitting models or regenerating saved
figures. Changes to rendering behavior should exercise the relevant figure
tests and a saved-result preview before release.
