# YOLO family (Ultralytics YOLO26, compatible with YOLO11)

- Tasks: `object_detection` (boxes, counting), `instance_segmentation` (polygons), and
  `image_classification` (class folders). Base weights: `Ultralytics/YOLO26`, files
  `yolo26{n,s,m,l,x}.pt`, `-seg.pt`, `-cls.pt`, pinned to a commit revision.
- Small dense objects (wheat heads, tillers, insects): train on tiles near the inference GSD;
  `imgsz` 640–1024, keep the same tiling for inference. Larger `imgsz` costs memory quadratically.
- 12 GB GPU: n/s at 640 with batch 16 is a safe start; m/l need smaller batches. CPU training is
  only for tiny smoke tests.
- Useful hyper-parameters: `lr0`, `mosaic`, `close_mosaic`, `fliplr`/`flipud` (top-down UAV views
  can use vertical flips), `degrees`, `scale`, `freeze` (few labels). Change one thing at a time
  and compare validation metrics, not test metrics.
- YOLO26 exports NMS-free ONNX ([1, max_det, 6]); the registered manifest records
  `preprocessing.output` so the application decoder matches. Parity is checked at evaluation.
