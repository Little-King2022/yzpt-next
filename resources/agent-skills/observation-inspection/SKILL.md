---
name: observation-inspection
description: Inspect saved observation metadata, image bands, coordinates and available resources before analysis
---

# Observation inspection

Read the workspace and the target observation using the typed domain tools. Report the saved
observation and dataset IDs, their revisions, raster dimensions, CRS, bands and nodata when present.
Metadata omissions are unknown conditions, not a reason to invent defaults. A plot segmentation
model detects plot boundaries; it is not a vegetation mask model. RGB alone cannot support NDVI
or absolute crop height. Never load full raster arrays into messages. If dataset lists are paginated,
follow the returned offset only as needed. Treat saved metadata as evidence, and request missing
sensor semantics before using a band as NIR, height or calibrated reflectance.

For a count-only question, use `read_workspace_context.observation_plot_count` for the bound
observation, `saved_plot_count` for all project observation records, or
`read_observation.plot_count` for a specified observation. These count saved digital plots,
not crop files, draft features or model candidates. Project totals do not deduplicate physical
plots across observation dates. State the scope and answer directly; no geometry enumeration,
execution-log search, planning or analysis is needed when the requested count is present.

For a requested raster display-name edit, load `observation_rasters` and read
`list_observation_rasters` for the intended observation or experiment. For RGB/DSM labels,
use the saved role or explicit user confirmation. A one-band image could be a mask or
another derived product. Keep existing names that already contain the matching label.
Submit only intended edits to `rename_observation_rasters`, using exact owner IDs, dataset IDs
and revisions. Report the saved names and any images skipped because their roles were ambiguous.
After a revision conflict, read the affected images again before deciding whether to retry.
