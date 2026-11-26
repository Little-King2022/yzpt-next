---
name: migrated-models
description: Use migrated ONNX tiller disease insect and growth-stage models with real preprocessing provenance probabilities detections and explicit scientific limits
---

# Migrated trained models

Load `science_extensions` and read `read_legacy_model_algorithms`. Select an actual available
model for its declared task, saved RGB dataset and saved plots. Never swap the plot boundary
segmenter, spike detector, tiller detector or stage classifier. Known RGB roles cannot be NIR.

Submit `submit_legacy_model_analysis` as a persistent Job. Call `await_jobs` to end the turn and inspect
measurements, class probabilities, detection files, input/model SHA, preprocessing and QC.
Detection values are counts of the model's targets. They are not disease/insect severity grades,
incidence rates or yield estimates. A valid zero detection is not proof of biological absence.
Growth-stage labels are categorical; preserve `value_text` and probabilities. The legacy leaf_age
checkpoint predicts eight growth stages, not numeric leaf count or age. Never cast class IDs to
continuous phenotype values for regression. Classification on plot crops may be outside the
training domain; retain that warning and do not claim agricultural accuracy without truth.

The migrated lodging operation is an explicit grayscale threshold heuristic, not a trained
validated lodging model. Preserve its algorithm definition and unvalidated QC. Old LAI, nitrogen,
yield, quality and leaf-color empirical formulas remain pending calibration per user decision.

Use the auto device policy for actual available CUDA and the shared GPU slot; a failed CUDA path
must explicitly report CPU fallback and the real execution provider, never claim unobserved GPU
execution. CPU parity does not by itself establish CUDA execution.

Inputs remain read-only. Results use the shared transaction and measurement/Job registry. Source
PyTorch checkpoints are converted once with recorded export versions; product inference uses
registered ONNX and verified preprocessing. Failed/missing models must return an actionable
error rather than a fabricated result. Use classified/graduated maps only for genuine outputs.
