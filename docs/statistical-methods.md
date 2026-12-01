# Statistical methods and protocol

[Back to the README](../README.md) · [Detailed specification index](../specs/README.md)

## Data and model rules

Protocol 3 models Condition with sections nested in animals. The response type determines
candidate families. Review separates numerical eligibility, diagnostic warnings, model
recommendation, and the user's exact-candidate approval. Gaussian screening uses ML and
final fitting uses REML. Gaussian inference uses Satterthwaite; GLMM omnibus inference
uses a full-versus-null LRT or an explicitly requested completed null bootstrap.

The [statistical analysis contract](../specs/statistical-analysis-spec.md) owns formulas,
families, diagnostics, bounded-response checks, Section-refit criteria, inference, EMMs,
and contrasts. Read it before changing statistical behavior.

## Related contracts

- [Data transformation](../specs/data-transformation-spec.md): hierarchy, retained sample,
  exclusions, count denominators, scale conversion, and CLI/UI differences.
- [Workflow execution](../specs/workflow-execution-spec.md): approvals, exact checkpoints,
  explicit refits, bootstrap execution, interruption, and retries.
- [Persistence/provenance](../specs/persistence-provenance-spec.md): immutable revisions,
  evidence integrity, engine identity, and historical compatibility.
- [Reporting/export](../specs/reporting-export-spec.md): methods text, table precision,
  provisional warnings, and approved bundles.
- [Figure generation](../specs/figure-generation-spec.md): retained FOV violins,
  animal-condition means, EMM ±1 SE bars, brackets, and immutable PNG/PDF artifacts.

## Updated RG protocol

[Protocol 3](RG_LMM_Protocol_3.docx) and the [figure source document](script_violin_bar_chart.docx)
remain the source requirements. Companion scripts were unavailable; application helpers
recreate the required functionality. Where older Wald examples conflict with Protocol 3's
GLMM guidance, implemented primary inference follows LRT/bootstrap. Historical runs keep
their original methods and provenance; they are not relabelled as newer inference.

Accepted presentation decisions distinguish full-precision table/export values from
rounded figure annotations. Exact rules and implementation gaps belong to their owning
specs. [Validation](validation.md) records dated checks, including real-R and browser
coverage; a documentation update does not imply another statistical validation run.

Method references: [glmmTMB fit diagnostics](https://glmmtmb.github.io/glmmTMB/articles/troubleshooting.html),
[DHARMa reference](https://www.stat.ethz.ch/CRAN/web/packages/DHARMa/refman/DHARMa.html),
and [emmeans transformations](https://rvlenth.github.io/emmeans/articles/transformations.html).
