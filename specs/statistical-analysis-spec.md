# Statistical analysis specification

## Purpose and status

Read this for fitting, candidate eligibility/recommendation, diagnostics, and inference.
This owns statistical rules; [transformation](data-transformation-spec.md) owns the sample,
[workflow](workflow-execution-spec.md) owns approvals, and [figures](figure-generation-spec.md)
owns visualization. Inspected source: `171896afac3227f5c80b0f23c62c8cf8b787a9a1`.
Protocol is `rg-3`, result/config contract 3. Sources are [Protocol 3](../docs/RG_LMM_Protocol_3.docx)
and [figure requirements](../docs/script_violin_bar_chart.docx). Unavailable companion
scripts are implemented by the repository's own helpers. Older Wald examples do not
override Protocol 3's GLMM LRT guidance.

## Inputs, outputs, and defaults

Default formula is `Response ~ Condition + (1 | Animal/Section)`; the fit uses the
normalized response where appropriate. Successes/trials use a binomial count response.
Sum-to-zero contrasts are set before fitting. Outputs include candidate records,
structured variances, diagnostics, checkpoints, final model, tests, EMMs, and methods text.

| Declared outcome | Candidates |
| --- | --- |
| Unbounded continuous | `Gaussian_LMM`; `Gamma_GLMM` with log link if strictly positive |
| Counts | `Poisson_GLMM` and `NegBinomial_GLMM` (NB2), log link |
| Percent/proportion | Gaussian and `Beta_GLMM`; `OrderedBeta_GLMM` replaces beta at endpoints |
| Successes/trials | `BetaBinomial_GLMM` |

DHARMa defaults: 500 simulations, seed 42; workflow permits 250–10,000 simulations.
Bootstrap is off by default, applies to GLMM omnibus inference, and defaults to 500
replicates (500–10,000), saved seed, and a separate 7,200-second timeout.

## Fitting, diagnostics, and structural invariants

- Gaussian screening uses ML; the approved Gaussian final fit uses REML. Never rank
  final REML AIC against screening ML AIC or compare incompatible response scales.
- Candidate numerical eligibility requires an OK fit, convergence, positive-definite
  Hessian, finite AIC, valid diagnostic p-values, and complete required diagnostic plots.
  Summary text and persisted evidence are additionally checked at workflow approval.
- DHARMa records uniformity, two-sided dispersion, one-sided overdispersion, and outlier
  tests; `overall_pass` uses the principal diagnostic tests at .05. It is not proof of
  adequacy. Gaussian evidence includes Q-Q and fitted/residual-spread plots. Human visual
  review remains necessary. Diagnostic rejection can produce provisional warnings;
  missing diagnostics or numerical failures are hard blocks.
- Prefer a diagnostic-passing Gaussian, then an appropriate passing alternative;
  Poisson has the default count preference when its diagnostics pass. Otherwise use
  compatible AIC comparisons and preserve warnings on provisional recommendations.
- Bounded Gaussian preference also requires conditional predictions and 95% EMM
  intervals inside [0,1], and boundary concentration no greater than 10% at values
  `≤0.05` or `≥0.95`. Otherwise recommend an eligible beta-family alternative.
  Bounded families have no shared cross-family AIC ranking. Human selection remains.
- A nested candidate with negligible Section SD and non-negligible Animal can request
  explicit Section removal: tolerance `1e-4 × residual SD` for Gaussian, `1e-4` on the
  GLMM link scale. Such a Section-refit-eligible candidate is blocked at approval until
  the explicit refit is reviewed. The alternative retains Animal and needs its own checks.
- Never remove Animal automatically. A new collapsed component in final Gaussian REML
  fitting blocks progression and requires revision; no implicit structural substitution.

## Inference contracts

- Gaussian: dispatch the lmerTest Type III F-test with explicit Satterthwaite degrees
  of freedom. EMMs and contrasts also explicitly use Satterthwaite.
- GLMM: compare full model to a null without Condition, with identical retained rows,
  family, and random structure. Both fits must pass numerical checks. Use the nested
  likelihood-ratio statistic and parameter-count degrees of freedom.
- Requested bootstrap simulates under the null and refits both models per replicate.
  Report `(exceedances + 1)/(replicates + 1)`, Monte Carlo SE, and a binomial interval.
  Success makes bootstrap primary and retains LRT as supporting evidence. A failed fit
  aborts the requested bootstrap as incomplete; timeout/cancellation cannot become a
  completed LRT fallback. Retry starts a new attempt, not a partial-replicate resume.
- `primary_test` contains term, method, statistic, numerator/denominator df where
  applicable, p-value, and bootstrap metadata when applicable. `omnibus` contains that
  test; `anova` is an explicit-method compatibility alias. These must agree.
- EMMs condition on zero random effects. Estimates, SEs, and intervals are converted
  back to declared percent/proportion units. They are not raw group means.
- Two conditions require omnibus results and EMMs; pairwise output is legitimately empty.
  More than two require every Tukey-adjusted pair with stable `group1`/`group2` identities.
  Gaussian uses response differences; log links use ratios; beta families use odds ratios.
  Explicit additive contrasts regrid to response differences. GLMM pairwise Wald tests
  remain separately labelled and are not bootstrapped.

## Compatibility and gaps

Historical generic ANOVA/family-only results remain readable with their original methods.
Do not relabel old Wald results as LRT or infer a missing bootstrap. The implementation
does not infer offsets/exposure, zero inflation, random slopes, extra covariates, or
longitudinal correlation. Count rates with unequal exposure need an extended specification.
Selection and post-selection inference require scientific review. Source inspection does
not establish current dependency agreement or statistical adequacy for a user's dataset.

## Source and verification

- Sources: [analysis](../r/analysis.R), [recommendation rules](../r/protocol.R),
  [inference](../r/inference.R), [workflow assessment](../pipeline/workflow.py).
- Tests: [protocol rules](../tests/test_protocol.py), [protocol 3](../tests/test_protocol3.py),
  [direct-R inference](../tests/test_inference.R), [R recommendation cases](../tests/test_protocol.R).
- For statistical changes, verify all applicable families, ML/REML separation, explicit
  refit, direct-R inference agreement, seeded bootstrap/failure handling, and two-/four-group
  outputs in an R-enabled isolated environment. Documentation changes do not need refits.
