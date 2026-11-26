packages <- c("lme4", "lmerTest", "glmmTMB", "DHARMa", "car", "emmeans", "performance", "jsonlite", "see", "ggplot2", "patchwork")
for (p in packages) if (!requireNamespace(p, quietly=TRUE)) stop(paste("Missing package", p))
cat(jsonlite::toJSON(list(R=R.version.string, packages=as.list(setNames(vapply(packages, function(p) as.character(packageVersion(p)), character(1)), packages))), auto_unbox=TRUE))
