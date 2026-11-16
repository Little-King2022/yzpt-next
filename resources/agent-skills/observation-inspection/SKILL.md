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
