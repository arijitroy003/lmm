# Exercise the production serialization call without fitting a model.
calls <- Filter(function(x) is.call(x) && identical(x[[1]], quote(jsonlite::write_json)),
                as.list(parse(file="r/analysis.R")))
stopifnot(length(calls) == 1L)
result <- list(p_value=c(1.026396835e-49, 0.00009999999999999999,
                        0.0001, 0.00010000000000000002,
                        0.049999999999999996, 0.05, 0.4809432718645987,
                        0.9583712345678912, 0.9999999999999999, 1))
args <- c("unused", "unused", tempfile(fileext=".json"))
eval(calls[[1]])
restored <- jsonlite::read_json(args[3], simplifyVector=TRUE)
stopifnot(identical(result$p_value, restored$p_value))
unlink(args[3])
cat("Full precision R result serialization passed\n")
