---
name: preprocessing
description: Choose and validate an implemented raster preprocessing operation with persistent Job evidence
---

# Preprocessing

Inspect the observation and input dataset references first. Choose the implemented operation and
parameters needed for the user's goal; there is no mandatory business pipeline. Submit raster work
through submit_preprocess and retain the returned Job ID. Read or briefly wait for the Job until
its real state is known. A submitted Job is not a completed output. On failure inspect the concrete
error and revise parameters or ask for missing inputs. Read existing Jobs before a continuation;
never resubmit an accepted operation solely because a stream disconnected. Radiometric correction,
geometric correction and spatial registration remain unavailable algorithms. Preserve source images
and publish derived output through the shared domain service. External conversion destinations
must use an existing user-selected directory.
