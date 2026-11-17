---
name: phenotype-analysis
description: Analyze actual saved plot measurements with correlation regression temporal alignment variety distributions screening geodetector and traceable DOCX reports
---

# Phenotype analysis

Load `phenotype_analysis`; read saved measurements and their units, QC, observation IDs and source
Jobs. Use explicit observations. Defaults select the latest complete Job per observation/trait;
pin `measurement_job_ids` for historical reproduction. Never silently blend repeated algorithm
outputs. Null and excluded QC records are missing, not zeros. Preserve exclusion counts.

Correlation uses pairwise complete values and returns r, p and n. Pearson assumes an appropriate
independent sample design; Spearman is rank association. P-values are unadjusted exploratory
tests unless stated otherwise. Correlation does not establish causation. Repeated dates of one
physical plot are not independent experimental replicates; compare observations separately when
inference matters. Constant or too-small samples do not support a finite coefficient.

Linear and ridge regressions return coefficients, residuals, R² and RMSE on fitting samples.
Label these as fitted-sample statistics, never predictive validation or yield calibration.
Geodetector q uses explicit quantile strata; it is exploratory explanatory association, not causal
evidence. Record bins and boundaries and do not call it an independent validated model.

Align temporal data strictly by `(experiment_id, plot_code)`. Plot record IDs differ by date.
Do not infer physical identity from similar coordinates or variety names. Missing dates remain
missing; duplicates need resolution. Group distributions use saved plot attributes. Disease
maps require genuine disease measurements; RGB greenness is not a disease grade.

Submit analyses through persistent Jobs, inspect actual results and warnings, then build reports
from saved analysis IDs using `submit_phenotype_report`. Reference source measurement IDs, Job
IDs and registered CSV/JSON/DOCX artifacts. Native scripts can inspect evidence but must not
replace domain publication or fabricate measurements. A report's narrative follows its numbers.
