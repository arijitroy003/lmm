# RG protocol recommendations support review; they do not score visual adequacy.
PROTOCOL_VERSION <- "rg-3"
PROTOCOL_SOURCE_SHA256 <- "f903fc458130a1f3722f8af824c233327a9a12064a17fdbc5ab0b01615d60b77"

candidate_eligible <- function(x) {
  r <- x$record
  d <- r$diagnostics
  p <- unlist(d[c("uniformity_p_value", "dispersion_p_value", "outliers_p_value")])
  isTRUE(r$status == "ok") && isTRUE(r$converged) && isTRUE(r$hessian_positive_definite) &&
    length(r$aic) == 1L && is.finite(r$aic) && length(p) == 3L &&
    all(is.finite(p) & p >= 0 & p <= 1) && is.null(d$error) &&
    !is.null(d$residual_plot) && !is.null(d$check_model_plot) && is.null(d$visual_error) &&
    (r$family != "Gaussian_LMM" || (!is.null(d$qq_plot) && !is.null(d$fitted_plot)))
}

recommend_candidate <- function(candidates) {
  eligible <- which(vapply(candidates, candidate_eligible, logical(1)))
  if (!length(eligible)) return(list(index = NA_integer_, reason = "No candidate has complete diagnostics and numerical validity."))
  families <- vapply(candidates, function(x) x$record$family, character(1))
  clean <- eligible[vapply(candidates[eligible], function(x) isTRUE(x$record$diagnostics$overall_pass) && (is.null(x$record$boundary_checks) || isTRUE(x$record$boundary_checks$acceptable)), logical(1))]
  gaussian <- intersect(clean, which(families == "Gaussian_LMM"))
  poisson <- intersect(clean, which(families == "Poisson_GLMM"))
  if (length(gaussian)) return(list(index = gaussian[1], reason =
    "Gaussian passes the diagnostic tests and is the protocol's default preference. Review the Q-Q and residual-spread plots before proceeding; AIC alone does not decide."))
  if (length(poisson)) return(list(index = poisson[1], reason =
    "Poisson passes the diagnostic tests. Review dispersion, residual plots and the NB2 AIC comparison before proceeding."))
  bounded <- intersect(clean, which(families %in% c("Beta_GLMM", "OrderedBeta_GLMM", "BetaBinomial_GLMM")))
  if (length(bounded)) return(list(index=bounded[1], reason="Bounded-family candidate passes diagnostics; Gaussian boundary or diagnostic checks were not adequate. Review the evidence."))
  pool <- if (length(clean)) clean else eligible
  if (any(families %in% c("Beta_GLMM","OrderedBeta_GLMM","BetaBinomial_GLMM"))) {
    alternatives <- intersect(eligible,which(families %in% c("Beta_GLMM","OrderedBeta_GLMM","BetaBinomial_GLMM")))
    return(list(index=if(length(alternatives)) alternatives[1] else pool[1],reason="Gaussian boundary or diagnostic checks were not adequate. Review the eligible bounded alternative with its diagnostic warnings; cross-family AIC ranking is not used."))
  }
  index <- pool[which.min(vapply(candidates[pool], function(x) x$record$aic, numeric(1)))]
  reason <- if (length(clean))
    "This candidate passes diagnostic tests while the simpler candidate does not or is ineligible. Review visual adequacy, distribution and AIC before proceeding." else
    "No candidate passes all diagnostic tests. This is a provisional AIC-ranked suggestion among numerically valid candidates with complete evidence; review the warnings and model specification."
  list(index = index, reason = reason)
}

choose_candidate <- function(candidates, family) {
  found <- which(vapply(candidates, function(x) identical(x$record$family, family), logical(1)))
  if (length(found) != 1L || !candidate_eligible(candidates[[found]]))
    stop("Requested model is absent or lacks complete diagnostics/numerical validity")
  found
}

# A new collapsed component in the final REML fit requires explicit revision,
# even if a different component was already negligible during screening.
new_structural_problem <- function(before, after) {
  cutoff <- function(record) {
    residual <- Filter(function(x) x$group == "Residual", record$random_effects)
    if (record$family == "Gaussian_LMM" && length(residual)) 1e-4 * residual[[1]]$sd else 1e-4
  }
  old <- setNames(vapply(before$random_effects,function(x)x$sd,numeric(1)),
                  vapply(before$random_effects,function(x)x$group,character(1)))
  any(vapply(after$random_effects,function(x) x$group != "Residual" && x$group %in% names(old) &&
    is.finite(x$sd) && x$sd <= cutoff(after) && old[[x$group]] > cutoff(before),logical(1)))
}
