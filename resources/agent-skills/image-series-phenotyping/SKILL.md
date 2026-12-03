---
name: image-series-phenotyping
description: Non-geospatial plant image time series, rosette instance traits, growth curves, repeated-measures statistics, literature verification and saved pipeline reproduction with existing research checkpoints.
---

# Image-series phenotyping

Use the global model workshop for ordinary plant photographs. Do not fabricate CRS, field plots,
region codes or observations. A research checkpoint can be used without training or production registration.

1. Read the user-supplied metadata with `inspect_image_series`. A CSV or column-/row-oriented JSON
   maps image path, subject, group and time. Image paths resolve inside the granted source directory.
   One plant is the experimental unit; images of that plant are repeated measurements. Check group
   counts, time completeness, duplicate subject-time pairs and path identity before execution.
2. Read provided reference code and papers with `read_cv_reference`. Record the actual scale and
   its source. Do not silently substitute a paper's scale for a notebook's different value.
   Existing Mask2Former checkpoints need local config, processor config and safetensors weights.
3. Submit `extract_image_series`, then `await_jobs`. Preprocessing enables resize, normalization and
   rescaling using the checkpoint's processor settings. Record confidence/mask/overlap thresholds.
   `union_arc` computes plant union and contour arc-length perimeter. `xor_boundary_pixels` is an
   explicitly named historical compatibility method: mask XOR and unique boundary-pixel count.
   It may differ when instance masks overlap; report the saved overlap QC. Empty masks are missing
   traits with a QC flag, not fabricated zero growth. Lengths are cm; areas are cm².
4. Read the completed study and visually inspect several actual segmentation previews with
   `view_image_study_plot`. No labels means segmentation accuracy is unverified. Unexpected masks
   or scale require investigation before interpreting biological effects.
   Use the study ID in the Job result, which differs from the Job ID. `read_image_study_file`
   reads registered CSV/JSON evidence without an extra directory grant. Inspect row-level QC;
   a small absolute overlap can still be substantial relative to a small early plant.
5. Submit `analyze_image_series`. For daily summaries choose `day`, which first averages each
   plant's observations in ceil(time) bins; for original time points choose `observation`.
   Mixed ANOVA uses subject as the repeated unit, group between subjects and time within subjects,
   with Greenhouse-Geisser correction. Tukey-Kramer compares one time-average per subject, not
   pooled image rows. A significant interaction limits interpretation of overall group effects.
   Report effect sizes, corrected p values where available, exclusions, n per group and assumptions.
   Missing time points fail by default; `complete_subjects` is a deliberate exclusion policy.
6. Read actual growth-plot pixels before giving a visual ranking. Distinguish visual curve ordering,
   mean ordering, significant pairwise differences and formal equivalence. Nonsignificance is not
   proof of equivalence. Do not force the user's reference conclusion when evidence disagrees.
   Before citing a pairwise p value, call `read_image_study_comparison` with both exact group
   labels. Bind the claim to that returned A/B pair; never copy a value from an adjacent table row.
7. Every extraction saves `recipe.json` and immutable source/model hashes. To reproduce, call
   `reproduce_image_series` with the source study and a new manifest or explicit subset. Verify
   new outputs against shared image hashes. Re-running the same images tests reproducibility,
   not independent generalization. Do not call identical metadata a new independent dataset.
8. For literature verification read relevant PDF pages; cite physical page numbers and the actual
   claim. Separate agreement in qualitative grouping from identical algorithms or numerical values.
   Deliver CSVs, masks, plots, statistical tables, recipe and QC through saved artifacts and specific
   result links using `EntityLink("cv_image_study", study_id, readable_label)` inside `render_ui`.
   These links render saved result cards with actual image previews and open the corresponding
   chart directly. Give analysis links readable trait/time-scale labels (e.g. daily growth curves),
   not just the extraction study or an operating-system path. Include the studies that contain the
   plots discussed in the answer. Do not redraw a substitute chart or rerun a Job to display it.
   A successful Job alone is not completion of the user's scientific task.

The workflow order is evidence-driven, not a mandatory DAG. Do not run a duplicate Job just to obtain
progress. When a capability fails, preserve its Job/logs, report the exact deficiency and use the
existing maintenance workflow for a reusable fix, then retry the original business operation.
