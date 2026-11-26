---
name: preprocessing
description: Choose and validate an implemented raster preprocessing operation with persistent Job evidence
---

# Preprocessing

Inspect the observation and input dataset references first. Choose the implemented operation and
parameters needed for the user's goal; there is no mandatory business pipeline. Submit raster work
through `submit_preprocess` and retain the returned Job ID. Call `await_jobs` to end the turn and
continue automatically with the terminal result. Use a status read only for a single check. On failure
inspect the concrete error and revise parameters or ask for missing inputs. Use saved results when continuing;
never resubmit an accepted operation solely because a stream disconnected. Radiometric correction,
geometric correction and spatial registration remain unavailable algorithms. Preserve source images
and publish derived output through the shared domain service. External conversion destinations
must use an existing user-selected directory.
