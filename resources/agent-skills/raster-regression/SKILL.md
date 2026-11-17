---
name: raster-regression
description: Fit or reuse a traceable sample-to-raster model with CRS-aware factor sampling disjoint grouped validation windowed COG prediction and residual evidence
---

# Sample-to-raster regression

Load `science_extensions`. Bind the observation, numeric response meaning/unit, explicit sample
source and each factor dataset/band/name. Samples may be saved numeric measurements or real
point/table/CSV data with declared coordinates/CRS/response/group fields. Stage classes are not
numeric responses. RGB proxies cannot manufacture calibrated LAI, nitrogen or yield labels.

Read factor metadata, nodata, units, scale/offset and CRS. Freeze actual input versions and sample
values. Exclude missing/invalid factors, duplicates and incomplete responses with recorded counts.
Reject insufficient/constant/degenerate training designs. Sample coordinates must be transformed
correctly; do not assume all datasets have the same grid or CRS.

Split by physical plot, spatial block or declared source group. Train and validation groups must
be disjoint. Never randomly split correlated points from the same plot and call that independent.
Keep training and held-out R²/RMSE/MAE separate, show n and the split protocol. Small within-field
holdout is not independent multi-site agricultural validation. Do not tune on holdout and then
claim it stayed untouched. External split labels must be explicit and checked.

Submit `submit_raster_regression` as a persistent Job. Inspect the saved model JSON, source hashes,
sample snapshot, residual CSV/GeoJSON, train/validation metrics and prediction COG. Predictions are
windowed on an explicit reference grid, preserve all factor masks and carry response units and
extrapolation warnings. Check actual pixel values and georeferencing, not just Job success.
Reusing a model must preserve feature order/meaning/units and record its source model ID.
Report extrapolation and domain limitations; never imply a new observation retrained the model
when it only reused coefficients. Keep old uncalibrated empirical formulas pending calibration.
