options(timeout = 600, repos = c(CRAN = "https://cloud.r-project.org"))
packages <- c("see", "ggplot2", "patchwork")
install.packages(setdiff(packages, rownames(installed.packages())), Ncpus = 2)
stopifnot(all(vapply(packages, requireNamespace, logical(1), quietly = TRUE)))
