# SAM 3 annotation

1. Use `save_cv_annotation_spec` to record the actual classes, descriptions, examples, target counts,
   geometry, tile size and GSD. Read `sample_cv_annotation_images` for a seeded, group-stratified
   image list. `read_cv_annotation_image` supplies existing pixel boxes for visual prompts.
2. Use `run_sam3_annotation` with the current revision. Give each class a short English noun phrase
   in `prompt`, with up to eight English `alternative_prompts`. An English phrase in the description
   can supply the main prompt. Ask for the intended English phrase when it is missing.
   Localized names remain class labels. The model evaluates the phrases separately and retains
   the highest-scoring overlapping proposal. The request exposes `confidence` and `mask_threshold`.
   Optional positive or negative exemplar boxes are attached to the same image and
   class. `refine` uses single-image box-prompt segmentation on an existing box and preserves its
   object ID across revisions. GSD is recorded as a requirement, and image pixels retain their
   original coordinate system. Use a manageable number of images.
3. Wait for the in-app approval covering the 3.44 GB weights and CUDA use. The worker downloads
   `facebook/sam3` through the Hub source policy (D-78), verifies SHA-256 and pins companion
   files to the same source and commit. The isolated cv-train runner receives local file paths.
   `check_sam3_access` checks Hugging Face metadata access only.
   If the approved Job returns `hub_gated`, report the access result and request authorized access.
4. Read the Job result, revision history and queue. SAM 3 proposals store a confidence, a frozen
   mask and `source=sam3 / review=unreviewed`. Use the workshop editor for human acceptance,
   rejection or correction, then `run_cv_annotation_checks` and review any findings. The Job
   skips locked test images. Use `accept_cv_annotation_revision` once review is complete and
   pass the chosen revision to `create_dataset_snapshot`.

The runtime uses transformers SAM 3 concept segmentation and the single-image tracker model for
box prompts. It uses float16 and image/tile-at-a-time processing within a bounded CUDA allocator.
The exact masks are stored in the revision. YOLO instances train from polygon contours and detection
trains from boxes. Fine-tuning, temporal tracking and applicability comparisons remain separate phases.
