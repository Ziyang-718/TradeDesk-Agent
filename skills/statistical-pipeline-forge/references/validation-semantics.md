# 0.8.0 Task-family results and validation semantics

Declare a product as `{"path":"scientific-result.json","contract":{"type":"scientific-v1"}}` in plan/run-pipeline. This is a versioned **result declaration validator**, not an automatic model auditor. It works with Python or R JSON outputs without regression residuals/coefficients. Legacy bind/run remains regression-v1; route classification, resampling and unsupervised work to the DAG. Never invent an outcome for a matrix.

The JSON object has exactly these fields (example in assets/scientific-result.json):
- schema_version: integer 1; task_family: regression, binary_classification, resampling_inference, unsupervised.
- estimand, units: substantive text; target: name, or null for unsupervised.
- validation: scheme, independent_unit, aggregation (pooled/mean_fold/single_estimate), weighting, positive integer n, selection_scope.
- features: actual fitted inputs, each with name, role (predictor/id/time), availability and fit_scope. Outcome/post_outcome roles and target as input are refused. These declarations must come from the fitted pipeline, not the candidate input table; verify actual transformer columns and training indices in project tests. Availability is text here, **not a point-time audit**; predictive tasks still require study/availability metadata.
- metrics: nonempty unique names, each with finite value, baseline, direction (minimize/maximize/descriptive), unit and threshold_policy. Predictive families require numeric baselines. Only inference/unsupervised may use null. Binary classification requires log_loss or brier; AUC/AP/accuracy/Brier ranges and known loss directions checked. No fake RMSE required. RMSE on binary probabilities can describe sqrt(Brier), but alone does not satisfy this contract.
- uncertainty: method and what it conditions on; limitations: nonempty list. Text completeness does not verify coverage or truthful implementation.

Baseline_not_improved is a visible flag, **not a failed experiment** or a hypothesis test. Improvement in a point estimate is not significance or practical utility. Small n<30 is a review prompt, not a universal validity threshold. Root report and manifest expose declarations independently of execution status and scientific_status. Without a prediction study the latter remains not_evaluated. With a study, protocol_checks_passed still only means the stated metadata checks passed. Neither certifies scientific validity.

## Required project experiments

Freeze independent units, target scale, selected features and evaluation design before final scoring. Actual transformed target must match declared estimand (e.g. log Salary versus raw Salary). Keep fit/selection/evaluation data separate. Baselines must use the same held-out rows, weights and aggregation and only permitted training information.

For regression/classification: test target proxies and feature roles; prove preprocessing and supervised feature selection are learned within every fold. Perturb final labels and append future rows; frozen fit/predictions must not change. High correlation is a review flag, never proof of leakage (Default balance, Income Education are counterexamples). A chronological field alone does not make an IID estimand invalid; future forecasting requires temporal validation. Report differences in target populations before interpreting random-versus-time/group score gaps.

For AUC/AP: pooled OOF and mean-fold are different estimands. Do not average nonlinear metrics as if decomposable. State observation versus group weights. Thresholds are selected only inside training/inner folds against a declared objective; report calibration/proper scores and rare-event prevalence. Do not choose the outer-test winner or switch the primary metric after seeing results.

For resampling: declare resampling units and preserve paired observations (Portfolio X/Y), clusters and temporal blocks where appropriate. A structurally appropriate bootstrap does not guarantee interval coverage: simulate under explicit scenarios, report Monte Carlo standard error/binomial intervals, and vary departures from those scenarios. Repeated splits are not independent replications. Fixed-OOF bootstrap intervals exclude model fitting/selection variation unless the entire pipeline is refitted.

For high-dimensional discovery: compare fold-local feature selection with an intentionally wrong global-selection negative control under permuted labels. Keep the control explicitly invalid and outside scientific evidence. Supervised accuracy does not validate unsupervised clusters; use stability, external labels where justified and independent replication. Declare multiplicity family and correction before interpreting selected features.

## External defect report disposition

The attachment's 18 files include Auto.data/Auto.csv duplicates, hence 17 independent datasets. Its INVALID counts are heuristic probe verdicts, not calibrated error rates. Strong correlation and failure to beat a baseline must not be turned into automatic scientific-invalid labels. Several reported defects describe older code: 0.7.1 already records plan incompleteness/time windows, logs/replay, auxiliary provenance and streaming. Nonzero exits still fail; never manually promote a manifest.

This release addresses D14/D16 through task-family result contracts and D15 through an actual descriptor capability probe. It does not silently guess CSV headers, auto-repair missing codes, certify provenance of derived tables, implement full resampling protocols, or infer truth from model output. Headerless/unnamed-index data still require an explicit adapter and a recorded original hash + cleaning ledger. Numeric-looking headers are not universally invalid; do not delete the first matrix row. Raw .data conversion must be declared, not relabelled without a ledger.
