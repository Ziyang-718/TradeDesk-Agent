# Base R adapter; explicit renv activation belongs in a production adapter.
out <- Sys.getenv("SF_RUN_DIR")
d <- read.csv(Sys.getenv("SF_DATA"), check.names=FALSE)
stopifnot(identical(names(d), c("x", "y")), nrow(d)>=10,
          is.numeric(d$x), is.numeric(d$y), all(is.finite(as.matrix(d))))
is_test <- ((seq_len(nrow(d))-1L) %% 5L)==0L
train <- d[!is_test,]; test <- d[is_test,]
stopifnot(var(train$x)>0)
model <- lm(y ~ x, data=train)
pred <- as.numeric(predict(model,newdata=test))
res <- test$y-pred
rmse <- sqrt(mean(res^2))
writeLines(sprintf('{"n_train":%d,"n_test":%d,"rmse":%.17g}',nrow(train),nrow(test),rmse),file.path(out,"metrics.json"))
write.csv(data.frame(term=c("intercept","x"),estimate=as.numeric(coef(model))),file.path(out,"coefficients.csv"),row.names=FALSE)
write.csv(data.frame(observed=test$y,predicted=pred,residual=res),file.path(out,"residuals.csv"),row.names=FALSE)
