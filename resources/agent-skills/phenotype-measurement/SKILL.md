---
name: phenotype-measurement
description: Compute reproducible plot coverage ExG spectral indices and zonal statistics with actual raster pixels saved geometry QC and versioned Recipes
---

# Phenotype measurement

Read saved observation, raster band semantics, CRS and plot revision. Load `phenotyping` and read
its algorithm catalog. Select explicit dataset IDs. Saved plots are authoritative; pending
detector candidates and unsaved Classic geometry are different inputs. Do not alter them.

RGB supports normalized ExG `2g-r-b`, coverage and VARI. Normalized channels use the RGB sum.
Coverage counts ExG greater than the chosen threshold divided by valid, non-shadow pixels;
record the threshold and shadow exclusion. Inspect nodata, valid counts and geometry overlap.
Missing and all-invalid plots produce nulls and QC, never fabricated zeros. Partial raster coverage
uses only observed valid pixels, never treats missing area as non-vegetation. The plot boundary
segmentation ONNX model is not a vegetation mask. RGB cannot supply NDVI; use actual NIR metadata.
Zonal statistics on DSM are elevation statistics, not plant height without a ground reference.

For multi-stage plot height, list_observation_rasters by experiment and pair each requested
observation with its saved DSM. Use set_raster_elevation_metadata for documented source roles,
units and datums when needed. Ask for missing evidence rather than guessing a vertical unit.
Preflight then submit a phenotype batch with algorithms=["plant_height"]. Prefer ground_method="dtm"
and dtm_dataset_id for a suitable bare-ground DTM in the same trial with a confirmed matching
vertical datum. Without one, use ground_method="fit" for each flight independently. The fit uses
all saved plot boundaries to exclude canopies, even when outputting just one selected plot.
Call `await_jobs` with the accepted batch Job IDs to end the turn, then report blocked or failed dates
on automatic continuation. Read published measurements, link the measurement
batch or source Jobs and summarize by observation date, recorded growth stage and ground method.
The value is the plot P95 of signed pixel heights in metres. Preserve missing and flagged values,
and report fit RMSE or DTM provenance. Use confirmed trial-plot identities for longitudinal comparisons.

Submit known raster work as persistent `submit_phenotype_measurement` Jobs. Call `await_jobs` to end
the turn and continue automatically. Use `read_job` only for a single status check. Inspect published
measurements, mask datasets, JSON/CSV and artifact IDs.
Report the selected observation, saved plot count, denominator, algorithm version, input signature
and QC. Computational success does not establish agricultural accuracy without labeled truth.
Missing required bands is a valid constraint: explain it and select a supported method.

`panicle_count` runs the actual bundled spike detector on RGB plot windows. Preserve the model
hash, confidence, IoU, scale, input resolution and agricultural_accuracy_unverified QC. A valid
zero detection is not proof that a plot has no ears. Do not convert counts to density without
appropriate calibrated area and validation. This detector is distinct from plot segmentation.

`band_math` evaluates a bounded expression over actual b1, b2, ... pixel bands; it cannot run
Python code. Record expression, output unit, name and formula source. A user-supplied formula
does not validate an empirical LAI, nitrogen or yield calibration. Preserve unvalidated QC.
Never remap a known RGB band to NIR to evade missing-band validation.

After a successful validated result, `save_phenotype_recipe` preserves the method and evidence.
Replay binds a new explicit observation and raster, checks bands/geometry anew and creates a new
Job. Never copy old values to another date or change the database from a native script.
After interruption or context compression, reuse accepted Job IDs rather than resubmitting work.
