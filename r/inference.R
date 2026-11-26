# Protocol 3 inference. These helpers are also exercised directly by reference tests.
fit_valid <- function(fit) {
  if (inherits(fit, "glmmTMB")) return(isTRUE(fit$fit$convergence == 0) && isTRUE(fit$sdr$pdHess) && is.finite(AIC(fit)))
  h <- fit@optinfo$derivs$Hessian
  messages <- fit@optinfo$conv$lme4$messages
  messages <- messages[!grepl("boundary \\(singular\\) fit", messages)]
  isTRUE(all(fit@optinfo$conv$opt == 0)) && length(messages) == 0 &&
    !is.null(h) && all(eigen(h, symmetric=TRUE, only.values=TRUE)$values > 0) && is.finite(AIC(fit))
}

lrt_values <- function(null, full) {
  if (!fit_valid(null) || !fit_valid(full)) stop("Full and null models must both pass numerical checks")
  statistic <- 2 * (as.numeric(logLik(full)) - as.numeric(logLik(null)))
  df <- attr(logLik(full), "df") - attr(logLik(null), "df")
  if (!is.finite(statistic) || statistic < -1e-6 || df < 1) stop("Invalid nested likelihood comparison")
  statistic <- max(statistic, 0)
  list(term="Condition", method="Likelihood ratio test", statistic=statistic, df_num=df,
       df_den=NULL, p_value=pchisq(statistic, df, lower.tail=FALSE))
}

bootstrap_lrt <- function(null, full, repetitions, seed, emit=function(...) NULL) {
  observed <- lrt_values(null, full)$statistic
  set.seed(seed)
  exceed <- 0L
  statistics <- numeric(repetitions)
  emit("bootstrap_started", paste("Null simulation with", repetitions, "replicates"))
  for (i in seq_len(repetitions)) {
    simulated <- simulate(null, nsim=1)[[1]]
    value <- tryCatch({
      n <- suppressWarnings(lme4::refit(null, newresp=simulated))
      f <- suppressWarnings(lme4::refit(full, newresp=simulated))
      lrt_values(n,f)$statistic
    }, error=function(e) stop(structure(list(message=paste("Bootstrap incomplete at replicate",i,conditionMessage(e)), call=NULL,
      metadata=list(status="incomplete",requested=repetitions,completed=i-1,failed=1,seed=seed,exceedances=exceed)),class=c("bootstrap_incomplete","error","condition"))))
    statistics[i] <- value
    exceed <- exceed + as.integer(value >= observed)
    emit("bootstrap_progress", paste(i, "of", repetitions, "replicates completed; failures: 0"))
  }
  p <- (exceed+1)/(repetitions+1)
  interval <- binom.test(exceed, repetitions)$conf.int
  list(status="completed",requested=repetitions, completed=repetitions, failed=0L, exceedances=exceed, seed=seed,
       p_value=p, monte_carlo_se=sqrt(p*(1-p)/(repetitions+1)),
       monte_carlo_interval=as.numeric(interval), statistics=statistics,
       calculation="(exceedances + 1) / (completed + 1)")
}

inference <- function(fit, family, config, df, record, emit=function(...) NULL) {
  gaussian <- family == "Gaussian_LMM"
  if (gaussian) {
    a <- as.data.frame(stats::anova(fit, type=3, ddf="Satterthwaite"))
    primary <- list(term="Condition", method="Type III F-test (Satterthwaite)",
      statistic=a["Condition","F value"], df_num=a["Condition","NumDF"],
      df_den=a["Condition","DenDF"], p_value=a["Condition","Pr(>F)"])
    if (!is.finite(primary$df_den) || primary$df_den <= 0) stop("Finite Satterthwaite degrees of freedom required")
    emm <- emmeans::emmeans(fit, ~Condition, lmer.df="satterthwaite", lmerTest.limit=Inf)
    boot <- NULL; lrt <- NULL
  } else {
    emit("null_fit_started", "Same observations, family and random structure; Condition removed")
    null <- update(fit, . ~ . - Condition, data=df)
    lrt <- lrt_values(null, fit)
    primary <- lrt; boot <- NULL
    if (isTRUE(config$bootstrap)) {
      boot <- bootstrap_lrt(null, fit, config$bootstrap_replicates, config$seed, emit)
      primary$method <- "Parametric bootstrap likelihood ratio test"
      primary$p_value <- boot$p_value
      primary$bootstrap <- boot[setdiff(names(boot),"statistics")]
    }
    emm <- emmeans::emmeans(fit, ~Condition)
  }
  means <- as.data.frame(summary(emm, type="response", infer=c(TRUE,FALSE)))
  value_col <- intersect(c("emmean","response","rate","prob"), names(means))[1]
  if (is.na(value_col)) stop("No response-scale EMM estimate returned")
  multiplier <- if (identical(config$scale, "percent")) 100 else 1
  means$estimate <- means[[value_col]] * multiplier
  means$SE <- means$SE * multiplier
  means[[value_col]] <- means$estimate
  for (k in intersect(c("lower.CL","upper.CL","asymp.LCL","asymp.UCL"), names(means))) means[[k]] <- means[[k]] * multiplier
  pairwise <- list()
  contrast_scale <- if (gaussian || isTRUE(config$additive)) "response differences" else if (family %in% c("Beta_GLMM","OrderedBeta_GLMM","BetaBinomial_GLMM")) "odds ratios" else "response ratios"
  if (nlevels(df$Condition) > 2) {
    pair <- pairs(if (isTRUE(config$additive)) emmeans::regrid(emm, transform="response") else emm, adjust="tukey")
    pairwise <- as.data.frame(summary(pair, type="response", infer=c(TRUE,TRUE)))
    coefficients <- as.data.frame(coef(pair))
    keys <- grep("^c\\.", names(coefficients), value=TRUE)
    pairwise$group1 <- vapply(keys, function(k) as.character(coefficients$Condition[coefficients[[k]] > 0][1]), character(1))
    pairwise$group2 <- vapply(keys, function(k) as.character(coefficients$Condition[coefficients[[k]] < 0][1]), character(1))
    pairwise$adjustment <- "tukey"
    pairwise$method <- if (gaussian) "Satterthwaite t contrasts" else "Asymptotic Wald contrasts"
    if (contrast_scale == "response differences") {
      for (k in intersect(c("estimate","SE","lower.CL","upper.CL","asymp.LCL","asymp.UCL"), names(pairwise))) pairwise[[k]] <- pairwise[[k]] * multiplier
    }
  }
  sample <- config$profile$animals_per_condition
  ntext <- paste(vapply(sample, function(x) paste(x$Condition, x$animals, "animals"), character(1)), collapse="; ")
  methods <- paste("Response was analysed with", family, "using", record$formula,
    "fitted by", record$estimation_method, ". Condition was tested using", primary$method,
    "with sum-to-zero contrasts. EMMs and standard errors are on the", config$scale,
    "response scale", if(!is.null(config$response_units) && nzchar(config$response_units)) paste("(units:",config$response_units,")") else "", ", conditional on zero random effects. Residual diagnostics used DHARMa.",
    ntext, ";", config$profile$sections, "sections;", nrow(df), "fields of view.",
    "Design:", config$profile$design, ".",
    if (!is.null(record$refit_reason)) paste("Section was removed after explicit review:", record$refit_reason) else "",
    if (!is.null(boot)) paste("Bootstrap:", boot$completed, "replicates; seed", boot$seed, ".") else "",
    if (nlevels(df$Condition)>2) "Pairwise tests use Tukey adjustment; GLMM pairwise tests are not bootstrapped." else "Only the omnibus Condition test is reported for two groups.")
  list(primary_test=primary, omnibus=list(primary), anova=list(primary), lrt=lrt, bootstrap=boot,
       emmeans=means, pairwise=pairwise, pairwise_scale=contrast_scale, methods_text=methods,
       condition_levels=levels(df$Condition), sample_sizes=config$profile$animals_per_condition)
}
