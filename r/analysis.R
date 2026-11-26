args <- commandArgs(trailingOnly=TRUE)
if (length(args) != 3L) stop("Usage: analysis.R input.csv config.json result.json")
packages <- c("lme4","lmerTest","glmmTMB","DHARMa","car","emmeans","performance","jsonlite","see","ggplot2","patchwork")
for (pkg in packages) if (!requireNamespace(pkg, quietly=TRUE)) stop(paste("Missing R package",pkg))
script <- sub("^--file=", "", grep("^--file=", commandArgs(), value=TRUE)[1])
source(file.path(dirname(script), "protocol.R"))
source(file.path(dirname(script), "inference.R"))
options(contrasts=c("contr.sum","contr.poly"))
config <- jsonlite::fromJSON(args[2], simplifyVector=FALSE)
mode <- if (is.null(config$mode)) "all" else config$mode
if (!mode %in% c("all","screen","refit","final")) stop("Unknown execution mode")
emit <- function(event, detail) {
  cat("LMM_EVENT ", jsonlite::toJSON(list(event=event,detail=detail),auto_unbox=TRUE), "\n",sep="")
  flush(stdout())
}
runtime <- list(R=R.version.string, packages=as.list(setNames(vapply(packages,function(p) as.character(utils::packageVersion(p)), character(1)),packages)))
set.seed(config$seed)
df <- read.csv(args[1], colClasses=c(Animal="character",Section="character",FOV="character",Condition="character"))
stopifnot(all(c("Animal","Section","FOV","Condition","ModelResponse") %in% names(df)))
df$Animal <- factor(df$Animal); df$Section <- factor(df$Section)
df$Condition <- factor(df$Condition, levels=unlist(config$profile$condition_levels))
df$Response <- df$ModelResponse
stopifnot(!anyNA(df), all(is.finite(df$Response)), nlevels(df$Animal)>=2, nlevels(df$Condition)>=2)
config$scale <- config$profile$scale
save_plot <- function(name, draw, width=1200, height=700) {
  path <- file.path(dirname(args[3]), name)
  grDevices::png(path, width=width, height=height, res=110)
  tryCatch(draw(), finally=grDevices::dev.off())
  name
}
if (mode != "final") {
  save_plot("response-histogram.png", function() hist(df$Response,
    breaks=seq(min(df$Response), max(df$Response), length.out=16),
    main="Response distribution (retained observations)", xlab="Response"))
}

visual_diagnostics <- function(fit, label) {
  evidence <- list()
  tryCatch({
    if (inherits(fit, "merMod")) {
      evidence$qq_plot <- save_plot(paste0(label, "-qq.png"), function() {
        qqnorm(residuals(fit), main="Gaussian residual Q-Q plot"); qqline(residuals(fit))
      })
      evidence$fitted_plot <- save_plot(paste0(label, "-fitted.png"), function() {
        plot(fitted(fit), residuals(fit), xlab="Fitted response", ylab="Residual",
             main="Gaussian residuals versus fitted"); abline(h=0, lty=2)
      })
    }
    set.seed(config$seed)
    checks <- performance::check_model(fit)
    evidence$check_model_plot <- save_plot(paste0(label, "-check-model.png"),
      function() print(plot(checks)), width=1400, height=1400)
  }, error=function(e) { evidence$visual_error <<- conditionMessage(e) })
  evidence
}

# Diagnostics are evidence of misspecification, not proof of validity.
diagnose <- function(fit, label) {
  emit("diagnostics_started", label)
  tryCatch({
    residuals <- DHARMa::simulateResiduals(fit, n = config$simulations, seed = config$seed)
    u <- DHARMa::testUniformity(residuals, plot = FALSE)$p.value
    d <- DHARMa::testDispersion(residuals, alternative = "two.sided", plot = FALSE)$p.value
    over <- DHARMa::testDispersion(residuals, alternative = "greater", plot = FALSE)$p.value
    o <- DHARMa::testOutliers(residuals, plot = FALSE)$p.value
    plot_name <- save_plot(paste0(label, "-residuals.png"), function() plot(residuals))
    emit("diagnostics_completed", label)
    list(uniformity_p_value = u, dispersion_p_value = d, overdispersion_p_value = over,
         outliers_p_value = o, residual_plot = plot_name,
         overall_pass = all(is.finite(c(u, d, o))) && all(c(u, d, o) >= .05))
  }, error = function(e) list(overall_pass = FALSE, error = conditionMessage(e)))
}

fit_model <- function(family, stage="screening", structure="nested", candidate_id=NULL, refit_reason=NULL) {
  emit("fit_started", paste(stage,family,structure))
  response <- if (family == "BetaBinomial_GLMM") "cbind(Successes, Trials - Successes)" else "Response"
  formula_text <- paste(response, "~ Condition +", if (structure == "nested") "(1 | Animal/Section)" else "(1 | Animal)")
  formula <- as.formula(formula_text)
  messages <- character()
  fit <- tryCatch(withCallingHandlers({
    switch(family,
      Gaussian_LMM=lmerTest::lmer(formula,data=df,REML=stage=="final"),
      Gamma_GLMM=glmmTMB::glmmTMB(formula,data=df,family=Gamma(link="log")),
      Poisson_GLMM=glmmTMB::glmmTMB(formula,data=df,family=poisson(link="log")),
      NegBinomial_GLMM=glmmTMB::glmmTMB(formula,data=df,family=glmmTMB::nbinom2(link="log")),
      Beta_GLMM=glmmTMB::glmmTMB(formula,data=df,family=glmmTMB::beta_family()),
      OrderedBeta_GLMM=glmmTMB::glmmTMB(formula,data=df,family=glmmTMB::ordbeta()),
      BetaBinomial_GLMM=glmmTMB::glmmTMB(formula,data=df,family=glmmTMB::betabinomial()))
  },warning=function(w) {messages <<- c(messages,conditionMessage(w));invokeRestart("muffleWarning")}),error=function(e)e)
  if (is.null(candidate_id)) candidate_id <- paste(config$attempt_id, family, structure, sep=":")
  record <- list(candidate_id=candidate_id, family=family, stage=stage, random_structure=structure,
    formula=formula_text, selected=FALSE, refit_reason=refit_reason, estimation_method=if(family=="Gaussian_LMM" && stage=="final") "REML" else "ML",
    status="failed", warnings=messages, aic_comparison_group=if(config$outcome_type %in% c("bounded","binomial_counts")) family else config$outcome_type)
  if (inherits(fit,"error") || is.null(fit)) {record$error <- if(is.null(fit)) "Unsupported family" else conditionMessage(fit); return(list(fit=NULL,record=record))}
  tmb <- inherits(fit,"glmmTMB")
  vc <- if(tmb) glmmTMB::VarCorr(fit)$cond else lme4::VarCorr(fit)
  variances <- lapply(names(vc),function(name) list(group=name,variance=as.numeric(vc[[name]][1,1]),sd=sqrt(as.numeric(vc[[name]][1,1]))))
  record$random_effects <- variances
  if (!tmb) record$random_effects <- c(variances,list(list(group="Residual",variance=sigma(fit)^2,sd=sigma(fit))))
  section_sd <- unlist(lapply(variances,function(x) if(grepl("Section",x$group)) x$sd else NULL))
  animal_sd <- unlist(lapply(variances,function(x) if(x$group=="Animal") x$sd else NULL))
  tol <- 1e-4 * if(tmb) 1 else sigma(fit)
  singular <- if(tmb) isTRUE(performance::check_singularity(fit,tolerance=1e-8)) else lme4::isSingular(fit,tol=1e-4)
  record$section_refit_eligible <- structure=="nested" && length(section_sd)==1 && section_sd <= tol && length(animal_sd)==1 && animal_sd > tol
  record$section_refit_reason <- if(record$section_refit_eligible) paste("Section SD",signif(section_sd,6),"is at or below",signif(tol,6),"; Animal SD",signif(animal_sd,6),"is retained") else NULL
  record$singular_fit_warning <- singular || record$section_refit_eligible
  record$converged <- fit_valid(fit)
  record$hessian_positive_definite <- if(tmb) isTRUE(fit$sdr$pdHess) else {
    h <- fit@optinfo$derivs$Hessian; !is.null(h) && all(eigen(h,symmetric=TRUE,only.values=TRUE)$values>0)
  }
  record$aic <- AIC(fit); record$bic <- BIC(fit); record$log_likelihood <- as.numeric(logLik(fit))
  record$status <- if(fit_valid(fit)) "ok" else "invalid"
  record$summary_text <- paste(capture.output(summary(fit)),collapse="\n")
  fixed <- if(tmb) summary(fit)$coefficients$cond else coef(summary(fit))
  record$fixed_effects <- data.frame(term=rownames(fixed),fixed,row.names=NULL,check.names=FALSE)
  record$random_effects_text <- paste(capture.output(if(tmb) glmmTMB::VarCorr(fit) else lme4::VarCorr(fit)),collapse="\n")
  label <- paste(stage,family,structure,sep="-")
  record$diagnostics <- c(diagnose(fit,label),visual_diagnostics(fit,label))
  if (family=="Gaussian_LMM" && config$outcome_type=="bounded") {
    bounds <- tryCatch({
      em <- as.data.frame(summary(emmeans::emmeans(fit,~Condition,lmer.df="satterthwaite",lmerTest.limit=Inf),infer=c(TRUE,FALSE)))
      list(boundary_fraction=config$profile$boundary_fraction,
        fitted_outside=any(fitted(fit)<0 | fitted(fit)>1),
        interval_outside=any(em$lower.CL<0 | em$upper.CL>1),
        acceptable=config$profile$boundary_fraction<=.1 && !any(fitted(fit)<0 | fitted(fit)>1) && !any(em$lower.CL<0 | em$upper.CL>1))
    },error=function(e) list(acceptable=FALSE,error=conditionMessage(e)))
    record$boundary_checks <- bounds
  }
  emit("fit_completed",paste(stage,family,structure,record$status))
  list(fit=fit,record=record)
}

candidates <- list(); notes <- character()
if (mode %in% c("final","refit")) {
  checkpoint <- readRDS(config$checkpoint_path)
  if (!identical(checkpoint$revision_hash,config$revision_hash) || !identical(checkpoint$protocol_version,PROTOCOL_VERSION) || !identical(checkpoint$runtime,runtime)) stop("Stale checkpoint revision, protocol, or R environment")
  source_candidates <- checkpoint$candidates
  key <- if(mode=="refit") config$refit_candidate_id else config$selected_candidate_id
  found <- which(vapply(source_candidates,function(x) identical(x$record$candidate_id,key),logical(1)))
  if(length(found)!=1) stop("Exact candidate absent from checkpoint")
  chosen <- source_candidates[[found]]
  if (!is.null(config$approved_formula) && !identical(chosen$record$formula, config$approved_formula)) stop("Checkpoint formula differs from approved candidate")
  if(mode=="refit") {
    if(!isTRUE(chosen$record$section_refit_eligible)) stop("Section refit is not eligible")
    candidates <- list(fit_model(chosen$record$family,structure="animal_only",refit_reason=chosen$record$section_refit_reason))
  } else {
    if(!candidate_eligible(chosen)) stop("Approved candidate is not eligible")
    candidates <- list(chosen)
  }
} else {
  families <- switch(config$outcome_type,
    continuous=c("Gaussian_LMM",if(all(df$Response>0)) "Gamma_GLMM"),
    discrete=c("Poisson_GLMM","NegBinomial_GLMM"),
    bounded=c("Gaussian_LMM",if(any(df$Response==0 | df$Response==1)) "OrderedBeta_GLMM" else "Beta_GLMM"),
    binomial_counts="BetaBinomial_GLMM",stop("Unknown outcome type"))
  candidates <- lapply(families,fit_model)
  if(config$outcome_type=="continuous" && any(df$Response<=0)) notes <- "Gamma skipped: responses must be strictly positive."
}
recommendation <- recommend_candidate(candidates)
valid <- which(vapply(candidates,candidate_eligible,logical(1)))
# Checkpoints also retain ineligible fits so an explicitly eligible section refit is possible.
if(mode %in% c("screen","refit")) {
  destination <- if(mode=="refit") config$output_checkpoint_path else config$checkpoint_path
  saveRDS(list(candidates=candidates,revision_hash=config$revision_hash,runtime=runtime,protocol_version=PROTOCOL_VERSION),destination)
  emit("checkpoint_saved","Candidate fits and diagnostics saved")
}
result <- list(schema_version=3,protocol_version=PROTOCOL_VERSION,models=lapply(candidates,`[[`,"record"),
  status="no_valid_model",warnings=notes,condition_levels=levels(df$Condition))
if(length(valid)) {
  best <- if(mode=="final") 1L else recommendation$index
  if(mode=="all" && !is.null(config$selected_family)) best <- choose_candidate(candidates,config$selected_family)
  for(i in seq_along(candidates)) {candidates[[i]]$record$selected <- i==best; candidates[[i]]$record$recommended <- i==recommendation$index}
  chosen <- candidates[[best]]
  result$models <- lapply(candidates,`[[`,"record")
  result$selected_family <- chosen$record$family; result$selected_candidate_id <- chosen$record$candidate_id
  result$recommended_family <- candidates[[recommendation$index]]$record$family
  result$recommended_candidate_id <- candidates[[recommendation$index]]$record$candidate_id
  result$recommendation_reason <- recommendation$reason
  result$status <- "screened"
  if(mode %in% c("all","final")) {
    final <- if(chosen$record$family=="Gaussian_LMM") fit_model("Gaussian_LMM","final",chosen$record$random_structure,chosen$record$candidate_id,chosen$record$refit_reason) else chosen
    final$record$stage <- "final"; final$record$selected <- TRUE
    result$models <- c(result$models,list(final$record))
    result$status <- "completed"
    result$approved_family <- chosen$record$family
    result$selection_source <- if(mode=="final") "reviewer" else "recommendation"
    if(!candidate_eligible(final) || new_structural_problem(chosen$record,final$record) || isTRUE(final$record$section_refit_eligible) || (isTRUE(final$record$singular_fit_warning) && !isTRUE(chosen$record$singular_fit_warning))) {
      result$status <- "final_fit_failed"
      result$warnings <- c(notes,"Final fit needs an explicit revised analysis; approved structure was not changed.")
    } else {
      emit("inference_started","Protocol 3 omnibus test and response-scale estimates")
      values <- tryCatch(inference(final$fit,final$record$family,config,df,final$record,emit),error=function(e) if(inherits(e,"bootstrap_incomplete")) list(inference_error=conditionMessage(e),bootstrap=e$metadata) else list(inference_error=conditionMessage(e)))
      result <- c(result,values)
      if(!is.null(result$inference_error)) result$status <- "inference_failed"
      emit("inference_completed",result$status)
    }
  }
}
result$data_review <- list(histogram_plot="response-histogram.png",visual_review_required=TRUE)
result$provenance <- list(protocol_version=PROTOCOL_VERSION,protocol_source_sha256=PROTOCOL_SOURCE_SHA256,
  seed=config$seed,simulations=config$simulations,contrasts=getOption("contrasts"),n_observations=nrow(df),
  runtime=runtime,scale=config$scale,session_info=capture.output(sessionInfo()))
jsonlite::write_json(result,args[3],digits=17,auto_unbox=TRUE,pretty=TRUE,na="null",null="null",dataframe="rows")
emit("result_saved",result$status)
