---
name: preprocessing
description: Choose and validate an implemented raster preprocessing operation with persistent Job evidence
---

# Preprocessing

Inspect the observation and input dataset references first. Choose the implemented operation and
parameters needed for the user's goal. Submit corrections through the focused tools below and other
raster operations through `submit_preprocess`. Retain the returned Job ID. Call `await_jobs` to end the turn and
continue automatically with the terminal result. Use a status read only for a single check. On failure
inspect the concrete error and revise parameters or ask for missing inputs. Use saved results when continuing;
never resubmit an accepted operation solely because a stream disconnected. Publish derived COGs through
the shared domain service. External conversion destinations must use an existing user-selected directory.

## Raster corrections

Load `domain_compute` and read the saved observation and `read_calibration_header`. Use the focused
tools `calibrate_raster`, `correct_atmosphere`, `correct_geometry` and `register_raster`.
Use `supported_inputs` to check whether the source can supply the requested physical quantity.
Page through observation datasets as needed. The run retains the original input revisions across pages.
For an upstream published dataset, use the header's `revision`
as `source_revision`. For a cross-observation reference use `reference_revision`. Confirm the physical
quantity from the sensor metadata, supplier calibration or user. A default TIFF scale of 1 and offset
of 0 only describe encoding. Ask for missing evidence in one question. Use coefficients in file band
order, skipping the alpha band. Give the result a recognizable name.

- **Radiometric** (`radiometric`). For raw DN, supply measured per-band `gains` and `offsets` with
  `gain_offset` and the stated `output_quantity`. For `empirical_line`, provide at least two distinct
  panel observations with per-band mean DN and known reflectances as fractions. Inspect fit errors
  and extrapolated pixels. Keep the calibration source identifiable in the conversation.
- **Atmospheric** (`atmospheric`). DOS1 accepts sun-angle-corrected TOA reflectance, expressed as a
  fraction after the stored scale and offset. `dark_percentile` uses percent and `dark_reflectance`
  uses a fraction. Check whether the scene actually contains dark targets. For at-sensor radiance
  in W/(m²·sr·µm), use `sixs_coefficients` with the acquisition-specific 6S xa/xb/xc per band.
  Rendered RGB, thermal data and already-corrected surface reflectance need a different workflow.
- **Geometric** (`geometric`). Supply a target CRS and at least three spatially distributed,
  non-collinear control pairs. src_x/src_y are source-CRS map coordinates and dst_x/dst_y are
  target-CRS map coordinates. Use a held-out checkpoint to assess accuracy when one is available.
- **Registration** (`registration`). Submit exactly two dataset IDs in moving, reference order.
  Either use `method="automatic"` for overlapping textured imagery or use `affine` with surveyed
  or manually matched points in each raster's CRS. For a reference from another observation of the
  same trial, read its current revision before submission. On poor automatic
  matching request better overlap or manual points. The output uses the reference's exact grid.

Wait for terminal publication. Report derived dataset, physical units or target grid and diagnostic
evidence (e.g. anomalous reflectances or GCP fit RMSE in pixels). Provide an exact dataset/map entry
when appropriate. Independent checkpoints or field measurements are needed for absolute accuracy.
