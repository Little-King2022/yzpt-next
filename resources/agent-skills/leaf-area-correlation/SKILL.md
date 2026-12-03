---
name: leaf-area-correlation
description: Leaf-only SAM on ordinary leaf photographs, projected pixel area with manual measurements, and agent-written correlation or regression analysis published to the shared Classic study workspace.
---

# Leaf area and manual measurements

Ordinary photos belong in the global model workshop. Never invent geographic fields, dates or plant IDs.
Use `inspect_leaf_images` to inspect the granted CSV and image paths; all original measurement columns
are preserved. Establish whether a row is a plant, leaf or photograph from the source study. A row count
does not establish biological independence. Record units only when the reference supports them.
If a source column lacks an explicit unit, keep its original numeric scale and mark the unit
unconfirmed in the report, exported column names and plot axes. Conventional units are not evidence.

Read the supplied model/reference code before choosing settings. `extract_leaf_images` runs a local SAM
ViT-H/L/B checkpoint in cv-train. The Leaf-only SAM filters follow the reference color, whole-plant,
shape and nested-mask steps. The historical code skips the first descending nested-mask index; the
recipe records that behavior. Defaults use RGB-to-HSV and mask union. Some historical code converts
an already RGB image with BGR-to-HSV and merges by XOR: `color_mode=reference_bgr, mask_merge=xor`
explicitly reproduces that behavior. Do not silently correct it while claiming numerical reproduction.
Save both union and XOR area and report overlap. Resized masks return to original image dimensions;
PLA is pixel² without a calibrated physical scale. Empty masks are missing values with QC, never zero.

Submit a small representative subset using exact `images` entries, `await_jobs`, read the published
study and view several real previews. Then process the complete set without deleting prior results.
Preview overlay colors are artificial. Compare original pixels (left) with masks (right); never
identify an object's original color or material from a colored overlay. For older overlay-only
previews, report visible boundary/coverage failures and uncertainty rather than inventing an object.
Keep parameters fixed; do not tune thresholds to match a reference correlation or use dry weight to
select masks. Report model/implementation hashes, image completeness, missing masks and deviations.

When no built-in analysis fits, write Python and call `run_image_research_script` on the saved CSV.
The script receives input path and output directory as its two arguments. Use pandas/scipy/matplotlib;
write reproducible analysis.py-derived outputs, CSV tables, PNG plots and `analysis.json` containing
`tables: [{title: "中文标题", rows: [{column: value}]}]` and `warnings: ["..."]`. JSON must contain finite
values or null. Keep a complete case cohort shared by both comparisons; report excluded rows and why.
Keep display tables concise: model, n, r, R² and p precede coefficients or long text. Put full precision,
confidence intervals and extended diagnostics in CSV or separate tables, and unit provenance in metadata.
For simple linear fits define response and predictor explicitly (normally W is the response), include
intercept, slope, n, Pearson r/p and R², and label physical units separately from pixel². Check constant
variables and insufficient pairs. Record suspicious source rows unchanged, then optionally run a
clearly labelled sensitivity analysis; never silently repair a presumed typo or discard an outlier.
Build numeric QC statements by looking up exact source rows, not by retyping remembered values.
Different plant IDs establish different plants, not statistical independence; state that assumption
and any pooling of varieties, harvest stages or blocks. If comparing merge definitions, keep the
reference definition as the primary result and label other fits as additional method comparisons.

Correlation is association, not segmentation accuracy or independent predictive validation. Shared
responses make correlations dependent; do not claim their difference is significant from separate
p values. No held-out prediction test means no validated generalization claim. Compare reference
values only after actual calculations; disagreement is a result, not a reason to force the numbers.
Matching a manual-area/dry-weight correlation checks those measurements and that calculation only;
neither variable depends on the segmentation model, so it does not validate SAM or its mask pipeline.

After every Job, inspect the real CSV/JSON and actual plot pixels. Use
the latest requested scope to decide what still needs computation. For a path, preview or interface
check, reuse published scientific results; do not regenerate parent analyses unless their inputs or
analysis method changed and the request calls for it. A small rerun never replaces the full cohort.
Execution counts come from actual Job records. A correction does not erase an earlier failed or
redundant execution; distinguish successful recovery from an intervention-free run.
Use
`EntityLink("cv_image_study", study_id, "中文结果名称")` for both extraction and script results, so the user
can open exact masks, scatter plots, tables, source and provenance in Classic. A successful segmentation
Job is not completion of the scientific task. Recover missing outputs with a follow-up in the same
conversation; preserve failed Jobs and logs for a general Harness fix.
