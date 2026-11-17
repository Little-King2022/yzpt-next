---
name: pointcloud-leaf
description: Inspect actual point-cloud units density and region before extracting traceable leaf-length width and inclination candidates through persistent native Jobs
---

# Point-cloud leaf candidates

Load `science_extensions`. Inspect the actual point-cloud dataset, format, CRS, coordinate units,
bounding box and point density. Prefer an explicit single-plant/leaf region. LAS coordinate scale
is quantization, not proof of the physical unit. Use header CRS/project metadata or the user's
explicit unit. Never silently treat millimeters as meters or horizontal CRS as a vertical datum.

Submit leaf work as a persistent pointcloud Job with explicit unit, ROI, voxel/connection/width
parameters and an optional saved plot association. Inputs remain read-only. Preserve source hash,
unit conversion, sampled point count, retained fraction, method/version and warnings. Streaming
LAS/LAZ extraction must not load an entire field into the model context or renderer.

The migrated method contracts and connects actual points to estimate root-to-tip candidate paths,
arc/chord length, local width and angle relative to the source Z axis. Confirm gravity alignment
before calling that a biological inclination. Paths are
candidate leaves, not annotated biological truth. Ground/whole-field surfaces, sparse points,
disconnected graphs and unresolved leaves cannot produce fabricated zero measurements. Respect
explicit failure/QC. A field UAV LAS may verify real processing while lacking leaf-level accuracy.

Read the registered result, per-leaf CSV and path/point evidence. Preserve missing values. Link
results to a plot only when a genuine saved plot and valid spatial relationship were selected;
unassociated plant clouds remain standalone results. Never infer physical plot identity or units.
