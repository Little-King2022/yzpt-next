# SegFormer family (semantic segmentation)

- Task: `semantic_segmentation` (one class per pixel; background is class 0). Data: paired
  `images/` + `masks/` (exact label maps are frozen at import) or COCO polygons (rasterized).
  YOLO cannot train this task; `family` defaults to `segformer`.
- Base weights: ImageNet-pretrained MiT encoders `nvidia/mit-b0` … `mit-b5` (`config.json` +
  `pytorch_model.bin`, pinned revision). `model_size` n/s/m/l/x selects B0/B1/B2/B3/B5.
- 12 GB GPU: B0/B1 at 512–640 with batch 8 is a safe start; B2+ needs a smaller batch. Use the
  tile size the masks were drawn at; `imgsz` resizes each tile to a square model input.
- Recipe: AdamW (`lr0` 6e-5 encoder, 10× for the decode head), `warmup_epochs`, polynomial decay
  to `lr0 × lrf`, cross-entropy plus `dice` × soft Dice (helps small foreground such as panicles),
  augmentation `fliplr`, `flipud`, `rot90` (nadir UAV tiles) and brightness `hsv_v`; `amp` on CUDA.
  Best checkpoint by validation mIoU; `patience` epochs without improvement stop early.
- Checkpoints keep optimizer, scheduler, AMP scaler, epoch and RNG state: `resume_cv_training`
  continues exactly.
- Evaluation reports mIoU (all classes), foreground IoU/Dice/precision/recall, pixel accuracy,
  per-class IoU, per-image coverage error (% of pixels) with per-group summaries and the
  lowest-IoU images. Parity: ONNX mIoU within 0.02 and the application decoder agreeing with
  PyTorch on ≥ 99 % of pixels.
- The registered ONNX takes `images` (1×3×S×S, ImageNet-normalized RGB) and returns `logits`
  (1×C×S×S); the manifest's `preprocessing` records resize, mean/std and labels.
- For a fixed training resolution, record the known model-input `training_gsd_cm` on the release
  or derive it with `read_cv_training_gsd` from the frozen training subset. If metadata does not
  establish a fixed GSD, ask the user. Project
  inference uses the RGB raster's georeference to resample to that scale, blends logits from
  overlapping tiles and measures valid classified pixels on the source grid.
- In the project Agent, pass the registered model ID, observation and RGB dataset to
  `try_cv_model` with `algorithm="semantic_coverage"`. Omit `plot_ids` for all saved plots,
  or set `whole_raster=true` to measure the entire raster. Set `class_raster=true` to publish
  a color-mapped GeoTIFF. The Classic model selector also offers the approved
  `task:semantic_segmentation` default. Check measurements, sampling parameters and model SHA
  in the Job evidence before describing results.
