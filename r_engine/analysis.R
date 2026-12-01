#!/usr/bin/env Rscript
# ==============================================================================
# LMM/GLMM Statistical Analysis Engine
# ==============================================================================
# This script is called via subprocess from the Python pipeline.
# It reads a CSV data file and a JSON config, performs model fitting,
# diagnostics, and post-hoc analysis, and writes results as JSON.
#
# Usage:
#   Rscript analysis.R <data_csv_path> <config_json_path> <output_json_path>
# ==============================================================================

suppressPackageStartupMessages({
  library(lme4)
  library(lmerTest)
  library(glmmTMB)
  library(DHARMa)
  library(car)
  library(emmeans)
  library(performance)
  library(jsonlite)
})

# ── Global Configuration ─────────────────────────────────────────────────────
# Set sum-to-zero contrasts globally (required for Type III ANOVA)
options(contrasts = c("contr.sum", "contr.poly"))

# ── Utility Functions ────────────────────────────────────────────────────────

safe_extract <- function(expr) {
  tryCatch(expr, error = function(e) NA)
}

check_convergence <- function(model) {
  # Check for convergence warnings in lme4/glmmTMB models
  if (inherits(model, "merMod")) {
    conv <- model@optinfo$conv
    return(list(
      converged = is.null(conv$lme4$messages),
      code = ifelse(is.null(conv$opt), 0L, conv$opt),
      singular = isSingular(model)
    ))
  } else if (inherits(model, "glmmTMB")) {
    fit_info <- model$fit
    return(list(
      converged = fit_info$convergence == 0,
      code = fit_info$convergence,
      singular = any(grepl("singular", tolower(capture.output(summary(model)))))
    ))
  }
  return(list(converged = TRUE, code = 0L, singular = FALSE))
}

check_hessian <- function(model) {
  # Check if the Hessian is positive definite
  tryCatch({
    if (inherits(model, "glmmTMB")) {
      # glmmTMB: check for positive definite Hessian via the sdr
      sdr <- model$sdr
      if (!is.null(sdr) && !sdr$pdHess) {
        return(FALSE)
      }
      return(TRUE)
    } else if (inherits(model, "merMod")) {
      # lme4: check via deviance function Hessian
      h <- model@optinfo$derivs$Hessian
      if (!is.null(h)) {
        eigenvalues <- eigen(h, symmetric = TRUE, only.values = TRUE)$values
        return(all(eigenvalues > 0))
      }
      return(TRUE)  # If no Hessian info, assume OK
    }
    return(TRUE)
  }, error = function(e) {
    return(NA)
  })
}

run_dharma <- function(model, n_sim = 1000) {
  # Run DHARMa quantile residual diagnostics
  tryCatch({
    sim_res <- simulateResiduals(fittedModel = model, n = n_sim, plot = FALSE)
    
    # KS test for uniformity
    unif_test <- testUniformity(sim_res, plot = FALSE)
    
    # Dispersion test
    disp_test <- testDispersion(sim_res, plot = FALSE)
    
    # Outlier test
    out_test <- testOutliers(sim_res, plot = FALSE)
    
    # Zero inflation test (mainly relevant for count data)
    zi_test <- tryCatch(
      testZeroInflation(sim_res, plot = FALSE),
      error = function(e) list(p.value = NA)
    )
    
    # Overall pass: all p-values > 0.05
    overall_pass <- all(c(
      unif_test$p.value > 0.05,
      disp_test$p.value > 0.05,
      out_test$p.value > 0.05
    ), na.rm = TRUE)
    
    return(list(
      uniformity_ks_statistic = safe_extract(unif_test$statistic),
      uniformity_p_value = unif_test$p.value,
      dispersion_statistic = safe_extract(disp_test$statistic),
      dispersion_p_value = disp_test$p.value,
      outlier_count = safe_extract(out_test$statistic),
      outliers_p_value = out_test$p.value,
      zero_inflation_p_value = safe_extract(zi_test$p.value),
      overall_pass = overall_pass
    ))
  }, error = function(e) {
    warning(paste("DHARMa diagnostics failed:", e$message))
    return(list(
      uniformity_ks_statistic = NA, uniformity_p_value = NA,
      dispersion_statistic = NA, dispersion_p_value = NA,
      outlier_count = NA, outliers_p_value = NA,
      zero_inflation_p_value = NA, overall_pass = NA
    ))
  })
}

extract_model_metrics <- function(model) {
  # Extract AIC, BIC, log-likelihood from a fitted model
  list(
    aic = AIC(model),
    bic = BIC(model),
    log_likelihood = as.numeric(logLik(model)),
    hessian_pd = check_hessian(model),
    convergence = check_convergence(model)
  )
}

run_anova_emmeans <- function(model, treatment_var, model_family) {
  # Run Type III ANOVA and compute EMMs with pairwise contrasts
  results <- list()
  
  # Type III ANOVA
  tryCatch({
    if (inherits(model, "merMod")) {
      aov_result <- car::Anova(model, type = 3, test.statistic = "F")
    } else {
      aov_result <- car::Anova(model, type = 3)
    }
    
    aov_df <- as.data.frame(aov_result)
    # Determine statistic column name
    stat_col <- intersect(c("F value", "F", "Chisq", "LR Chisq"), colnames(aov_df))
    stat_name <- if (length(stat_col) > 0) stat_col[1] else "Chisq"
    
    results$anova <- list(
      terms = rownames(aov_df),
      statistic_name = stat_name,
      statistic_values = if (length(stat_col) > 0) as.numeric(aov_df[[stat_col[1]]]) else rep(NA, nrow(aov_df)),
      num_df = if ("Df" %in% colnames(aov_df)) as.numeric(aov_df$Df) 
               else if ("df" %in% colnames(aov_df)) as.numeric(aov_df$df) else rep(NA, nrow(aov_df)),
      den_df = if ("Df.res" %in% colnames(aov_df)) as.numeric(aov_df$Df.res) 
               else if ("denDF" %in% colnames(aov_df)) as.numeric(aov_df$denDF) else rep(NA, nrow(aov_df)),
      p_values = if ("Pr(>F)" %in% colnames(aov_df)) as.numeric(aov_df[["Pr(>F)"]])
                 else if ("Pr(>Chisq)" %in% colnames(aov_df)) as.numeric(aov_df[["Pr(>Chisq)"]])
                 else rep(NA, nrow(aov_df))
    )
  }, error = function(e) {
    warning(paste("ANOVA failed:", e$message))
    results$anova <<- list(error = e$message)
  })
  
  # Estimated Marginal Means
  tryCatch({
    formula_emm <- as.formula(paste("~", treatment_var))
    
    if (model_family %in% c("Gamma_GLMM", "Poisson_GLMM", "NegBinomial_GLMM")) {
      # For GLMMs: compute on response scale (back-transformed)
      emm_obj <- emmeans(model, formula_emm, type = "response")
      # Also compute re-gridded pairwise contrasts (additive differences on response scale)
      emm_regrid <- regrid(emmeans(model, formula_emm))
      pw <- pairs(emm_regrid, adjust = "tukey")
    } else {
      # For Gaussian LMM: EMMs are already on response scale
      emm_obj <- emmeans(model, formula_emm)
      pw <- pairs(emm_obj, adjust = "tukey")
    }
    
    emm_summary <- as.data.frame(summary(emm_obj))
    pw_summary <- as.data.frame(summary(pw))
    
    results$emmeans <- emm_summary
    results$pairwise <- pw_summary
    
  }, error = function(e) {
    warning(paste("EMMs computation failed:", e$message))
    results$emmeans <<- list(error = e$message)
    results$pairwise <<- list(error = e$message)
  })
  
  return(results)
}

# ── Branch A: Continuous Outcomes ────────────────────────────────────────────

analyze_continuous <- function(df, treatment_var, subject_var, response_var) {
  cat("═══ Branch A: Continuous Outcomes Workflow ═══\n")
  
  formula_str <- paste(response_var, "~", treatment_var, "+ (1 |", subject_var, ")")
  formula_obj <- as.formula(formula_str)
  results <- list(branch = "continuous", models = list())
  
  # ── Step 1: Gaussian LMM (ML for AIC comparison) ────
  cat("Fitting Gaussian LMM (ML)...\n")
  m_gauss_ml <- tryCatch(
    lmer(formula_obj, data = df, REML = FALSE),
    error = function(e) { warning(paste("Gaussian LMM failed:", e$message)); NULL }
  )
  
  if (!is.null(m_gauss_ml)) {
    gauss_metrics <- extract_model_metrics(m_gauss_ml)
    gauss_dharma <- run_dharma(m_gauss_ml)
    results$models$Gaussian_LMM <- list(
      family = "Gaussian_LMM",
      estimation = "ML",
      formula = formula_str,
      metrics = gauss_metrics,
      dharma = gauss_dharma
    )
    cat(sprintf("  Gaussian LMM AIC: %.2f\n", gauss_metrics$aic))
  }
  
  # ── Step 2: Gamma GLMM (ML for AIC comparison) ────
  cat("Fitting Gamma GLMM (ML)...\n")
  m_gamma_ml <- tryCatch(
    glmmTMB(formula_obj, data = df, family = Gamma(link = "log")),
    error = function(e) { warning(paste("Gamma GLMM failed:", e$message)); NULL }
  )
  
  if (!is.null(m_gamma_ml)) {
    gamma_metrics <- extract_model_metrics(m_gamma_ml)
    gamma_dharma <- run_dharma(m_gamma_ml)
    results$models$Gamma_GLMM <- list(
      family = "Gamma_GLMM",
      estimation = "ML",
      formula = formula_str,
      metrics = gamma_metrics,
      dharma = gamma_dharma
    )
    cat(sprintf("  Gamma GLMM AIC: %.2f\n", gamma_metrics$aic))
  }
  
  # ── Step 3: AIC Comparison & Model Selection ────
  candidates <- Filter(Negate(is.null), list(Gaussian_LMM = m_gauss_ml, Gamma_GLMM = m_gamma_ml))
  
  if (length(candidates) == 0) {
    stop("All candidate models failed to converge.")
  }
  
  aics <- sapply(candidates, AIC)
  selected_name <- names(which.min(aics))
  cat(sprintf("\n✓ Selected model: %s (ΔAIC advantage: %.2f)\n", 
              selected_name, max(aics) - min(aics)))
  
  results$selected_model <- selected_name
  results$models[[selected_name]]$selected <- TRUE
  
  # ── Step 4: Final Refit & Inference ────
  cat("Performing final inference...\n")
  
  if (selected_name == "Gaussian_LMM") {
    # Refit with REML = TRUE for proper inference
    cat("Refitting Gaussian LMM with REML = TRUE...\n")
    m_final <- lmer(formula_obj, data = df, REML = TRUE)
    results$final_estimation <- "REML"
    final_family <- "Gaussian_LMM"
  } else {
    m_final <- m_gamma_ml
    results$final_estimation <- "ML"
    final_family <- "Gamma_GLMM"
  }
  
  # ANOVA & EMMs
  posthoc <- run_anova_emmeans(m_final, treatment_var, final_family)
  results$anova <- posthoc$anova
  results$emmeans <- posthoc$emmeans
  results$pairwise <- posthoc$pairwise
  
  # Final model metrics (after REML refit if applicable)
  results$final_metrics <- extract_model_metrics(m_final)
  results$final_dharma <- run_dharma(m_final)
  
  return(results)
}

# ── Branch B: Discrete Outcomes ──────────────────────────────────────────────

analyze_discrete <- function(df, treatment_var, subject_var, response_var) {
  cat("═══ Branch B: Discrete Outcomes Workflow ═══\n")
  
  formula_str <- paste(response_var, "~", treatment_var, "+ (1 |", subject_var, ")")
  formula_obj <- as.formula(formula_str)
  results <- list(branch = "discrete", models = list())
  
  # ── Step 1: Poisson GLMM ────
  cat("Fitting Poisson GLMM...\n")
  m_pois <- tryCatch(
    glmmTMB(formula_obj, data = df, family = poisson),
    error = function(e) { warning(paste("Poisson GLMM failed:", e$message)); NULL }
  )
  
  if (!is.null(m_pois)) {
    pois_metrics <- extract_model_metrics(m_pois)
    pois_dharma <- run_dharma(m_pois)
    results$models$Poisson_GLMM <- list(
      family = "Poisson_GLMM",
      estimation = "ML",
      formula = formula_str,
      metrics = pois_metrics,
      dharma = pois_dharma
    )
    cat(sprintf("  Poisson GLMM AIC: %.2f\n", pois_metrics$aic))
    
    # ── Step 2: Dispersion test ────
    disp_p <- pois_dharma$dispersion_p_value
    cat(sprintf("  DHARMa dispersion p-value: %.4f\n", disp_p))
    results$overdispersion_detected <- (!is.na(disp_p) && disp_p < 0.05)
  } else {
    results$overdispersion_detected <- TRUE  # Default to NegBin if Poisson fails
  }
  
  # ── Step 3: Negative Binomial GLMM (if overdispersed) ────
  m_nb <- NULL
  if (isTRUE(results$overdispersion_detected)) {
    cat("Overdispersion detected. Fitting Negative Binomial GLMM (nbinom2)...\n")
    m_nb <- tryCatch(
      glmmTMB(formula_obj, data = df, family = nbinom2),
      error = function(e) { warning(paste("NegBin GLMM failed:", e$message)); NULL }
    )
    
    if (!is.null(m_nb)) {
      nb_metrics <- extract_model_metrics(m_nb)
      nb_dharma <- run_dharma(m_nb)
      results$models$NegBinomial_GLMM <- list(
        family = "NegBinomial_GLMM",
        estimation = "ML",
        formula = formula_str,
        metrics = nb_metrics,
        dharma = nb_dharma
      )
      cat(sprintf("  NegBinomial GLMM AIC: %.2f\n", nb_metrics$aic))
    }
  }
  
  # ── Step 4: Model Selection ────
  candidates <- Filter(Negate(is.null), list(Poisson_GLMM = m_pois, NegBinomial_GLMM = m_nb))
  
  if (length(candidates) == 0) {
    stop("All candidate models failed to converge.")
  }
  
  aics <- sapply(candidates, AIC)
  selected_name <- names(which.min(aics))
  m_final <- candidates[[selected_name]]
  cat(sprintf("\n✓ Selected model: %s (AIC: %.2f)\n", selected_name, min(aics)))
  
  results$selected_model <- selected_name
  results$models[[selected_name]]$selected <- TRUE
  results$final_estimation <- "ML"
  
  # ── Step 5: ANOVA & EMMs ────
  cat("Performing final inference...\n")
  posthoc <- run_anova_emmeans(m_final, treatment_var, selected_name)
  results$anova <- posthoc$anova
  results$emmeans <- posthoc$emmeans
  results$pairwise <- posthoc$pairwise
  
  results$final_metrics <- extract_model_metrics(m_final)
  results$final_dharma <- run_dharma(m_final)
  
  return(results)
}

# ── Main Entry Point ─────────────────────────────────────────────────────────

main <- function() {
  args <- commandArgs(trailingOnly = TRUE)
  
  if (length(args) != 3) {
    stop("Usage: Rscript analysis.R <data_csv_path> <config_json_path> <output_json_path>")
  }
  
  data_path <- args[1]
  config_path <- args[2]
  output_path <- args[3]
  
  cat("══════════════════════════════════════════════\n")
  cat("  LMM/GLMM Statistical Analysis Engine\n")
  cat("══════════════════════════════════════════════\n")
  cat(sprintf("Data:   %s\n", data_path))
  cat(sprintf("Config: %s\n", config_path))
  cat(sprintf("Output: %s\n\n", output_path))
  
  # Read config
  config <- fromJSON(config_path)
  cat(sprintf("Treatment variable: %s\n", config$treatment_var))
  cat(sprintf("Subject variable:   %s\n", config$subject_var))
  cat(sprintf("Response variable:  %s\n", config$response_var))
  cat(sprintf("Outcome type:       %s\n", config$outcome_type))
  cat(sprintf("Contrast setting:   %s\n\n", paste(getOption("contrasts"), collapse = ", ")))
  
  # Read data
  df <- read.csv(data_path, stringsAsFactors = FALSE)
  cat(sprintf("Loaded %d rows × %d columns\n\n", nrow(df), ncol(df)))
  
  # Ensure factors
  df[[config$treatment_var]] <- as.factor(df[[config$treatment_var]])
  df[[config$subject_var]] <- as.factor(df[[config$subject_var]])
  
  # Route to appropriate analysis branch
  if (config$outcome_type == "continuous") {
    results <- analyze_continuous(
      df, config$treatment_var, config$subject_var, config$response_var
    )
  } else if (config$outcome_type == "discrete") {
    results <- analyze_discrete(
      df, config$treatment_var, config$subject_var, config$response_var
    )
  } else {
    stop(paste("Unknown outcome type:", config$outcome_type))
  }
  
  # Write results to JSON
  results_json <- toJSON(results, auto_unbox = TRUE, pretty = TRUE, na = "null", force = TRUE)
  writeLines(results_json, output_path)
  cat(sprintf("\n✓ Results written to: %s\n", output_path))
  cat("══════════════════════════════════════════════\n")
}

# Run main
main()
