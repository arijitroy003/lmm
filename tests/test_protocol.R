source("r/protocol.R")
model <- function(family, aic=10, clean=TRUE, valid=TRUE) list(record=list(
  family=family, aic=aic, status=if(valid) "ok" else "invalid", converged=valid,
  hessian_positive_definite=valid, diagnostics=list(overall_pass=clean,
    uniformity_p_value=.5, dispersion_p_value=if(clean) .5 else .01, outliers_p_value=.5,
    residual_plot="residuals.png", check_model_plot="check.png", qq_plot="qq.png", fitted_plot="fit.png")))
# Clean Gaussian is preferred even when Gamma has the smaller AIC.
x <- list(model("Gaussian_LMM", 20), model("Gamma_GLMM", 10))
stopifnot(recommend_candidate(x)$index == 1L, choose_candidate(x, "Gamma_GLMM") == 2L)
x[[1]]$record$diagnostics$overall_pass <- FALSE
stopifnot(recommend_candidate(x)$index == 2L)
x <- list(model("Poisson_GLMM", 20), model("NegBinomial_GLMM", 10))
stopifnot(recommend_candidate(x)$index == 1L)
x[[1]]$record$diagnostics$overall_pass <- FALSE
stopifnot(recommend_candidate(x)$index == 2L)
x[[2]]$record$diagnostics$overall_pass <- FALSE
stopifnot(grepl("provisional", recommend_candidate(x)$reason))
x[[2]]$record$status <- "invalid"
stopifnot(recommend_candidate(x)$index == 1L)
stopifnot(inherits(try(choose_candidate(x, "NegBinomial_GLMM"), silent=TRUE), "try-error"))
stopifnot(inherits(try(choose_candidate(x, "Gamma_GLMM"), silent=TRUE), "try-error"))
x[[1]]$record$diagnostics$check_model_plot <- NULL
stopifnot(is.na(recommend_candidate(x)$index))
cat("Protocol selection checks passed\n")
before <- list(family="Gaussian_LMM",random_effects=list(list(group="Animal",sd=0),list(group="Section:Animal",sd=.2),list(group="Residual",sd=1)))
after <- before;after$random_effects[[2]]$sd <- 0
stopifnot(new_structural_problem(before,after),!new_structural_problem(before,before))
