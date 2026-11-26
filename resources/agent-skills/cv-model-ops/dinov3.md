# DINOv3 frozen heads and applicability

- Supported backbones: `facebook/dinov3-{vits16,vitb16,vitl16}-pretrain-lvd1689m` for web
  and `facebook/dinov3-vitl16-pretrain-sat493m` for satellite imagery. Begin with ViT-S/16
  and a 224-pixel input. Input size must be divisible by 16. Download uses the approved
  workshop service, which can use the public ModelScope mirror. A `hub_gated` Job requires a
  change in access or configured source before retry.
- `extract_cv_features` takes a grouped `split_id`; it caches CLS features and optional patch tokens
  for train/val. Read the Job and its feature summary in the task. Models and applicability checks
  reuse entries when the revision, image bytes, dimensions and preprocessing match.
- `submit_cv_training` with `family=dinov3` trains a linear classification or semantic segmentation
  head. Set `base_repo`, `imgsz`, `base_revision` and `base_source` to the feature Job values to reuse them.
  Head settings include `epochs`, `batch`, `patience`, `seed`, `lr0` and `weight_decay`.
  Resume a cancelled run with `resume_cv_training`. The backbone stays frozen.
- `evaluate_cv_candidate` scores the locked test subset and compares PyTorch and ONNX through the
  application decoder. Report test image/group counts with Top-1/Top-5 or mIoU/foreground
  metrics. Register with `register_cv_model` after parity passes. The ONNX contains both the
  backbone and head, and its manifest records preprocessing and lineage.
- `check_cv_applicability` compares compatible library models and task candidates. Supply exactly
  one `dataset_id`, `snapshot_id` or granted `directory`. For directory labels specify their
  `directory_format` explicitly. To compare selected library models pass `library_model_ids`.
  The Job excludes locked test images by SHA-256. Dataset probes prioritize shared independent
  images, then fill each model's budget from images outside its training and validation splits.
  Overlapping fallback images contribute only to domain distance.
- `read_cv_applicability` returns the verdict, example IDs, `centroid_cosine_distance` (1 minus
  cosine similarity), MMD² and
  its within-training reference P95, plus real model metrics on labelled probes. No labels means
  distribution evidence and examples only. Missing lineage, unavailable artifacts, class mismatch
  and discovery-only Hub records are evidence gaps. Never infer accuracy or suitability from
  embedding similarity alone.
- Use the task metric, target score and minimum independent label count. Report each model's
  `scored_images` and `independent_images_available`, where available, with its score. Low
  independent label counts require more annotation. A small probe does not establish cross-season
  or cross-site performance.
