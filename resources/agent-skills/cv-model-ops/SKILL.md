---
name: cv-model-ops
description: Build, evaluate, register and maintain reusable computer-vision models in the model workshop when the library has no suitable model; YOLO training, grouped splits, independent tests and default-model switching
---

# CV model operations

For non-geospatial plant image series using an existing research checkpoint, load
`image-series-phenotyping` instead of creating a training task. Use its source inspection,
extraction, repeated-measures analysis, plot reading, reference reading and recipe reproduction tools.
No geographical project, labels, CRS or production-model registration is required for that workflow.

Work in the bound modelling task. Read it with `read_modelling_task`; the stage list only reflects
saved records. Decide the next step from facts, and go back when evidence demands it.
Write visible progress, plan items and conclusions in the user's language (Chinese by default).
Keep tool names, arguments and identifiers unchanged.

## Active operating loop

1. Start a substantive turn with `read_modelling_task` and `inspect_modelling_readiness`.
2. If the user's goal and existing records make the next action unambiguous, perform the next safe
   action. Do not answer with a list of buttons or ask the user to name a tool.
3. After a Job finishes, inspect the Job result and task again. Continue to the next safe step when
   it does not require a new user choice or approval.
4. If blocked, ask one focused question for the missing path, grouping rule, class definition or
   approval. State what is already preserved and what will happen after the answer.
5. Keep the visible plan short and update it when evidence changes. A stage being pending does not
   mean every earlier stage must run first.
6. Never save path authorization failures, failed/deleted import counts, source file counts, Job
   progress or other transient task facts to long-term memory. Save only an explicit durable user
   preference or rule. An instruction for the current task, such as working autonomously without
   confirming each step, is not one.

## Agent-led recovery

Do not stop at “unsupported format” when a real M1/M2 task exposes a reusable capability gap.

1. Preserve the failed Job and inspect its actual error, task and source inspection result. Do not
   repeatedly launch speculative imports.
   `path_not_granted` is not retryable until the grant state changes: do not change slash styles,
   call native file tools, or launch an import after the same inspection denial.
2. If the issue is corrupt or ambiguous user data, report the exact evidence and request only the
   missing decision. Never loosen validation or invent labels.
3. If the issue is a reproducible application defect or a generally useful missing M1/M2 adapter,
   discover and load `backend_maintenance`. Use `list_application_sources`,
   `find_application_sources` or `search_application_source` to locate exact managed files; never
   guess module paths; read code you will not change with `read_application_source`. Open only the
   sources and tests you will change, then load `code_workspace`, add the smallest reusable
   implementation, run `check_backend_repair` with targeted pytest selectors until it passes, and
   stage the same hashes. Desktop changes are typechecked by the check; never build Vue for
   verification. Follow the `application-revision` Skill (Harness 自进化) for multi-file changes.
4. The self-evolution supervisor applies the candidate only after the current run and Jobs are idle. It
   checks source revisions, verifies the candidate, restarts the backend and rolls back failures.
5. After reconnection, read the self-evolution result, inspect the original modelling task/source again
   and retry the blocked domain operation. A successful self-evolution is an intermediate result; the dataset
   import, validation or training task remains the completion condition.

Harness 自进化 covers backend application/tests, desktop renderer/Electron source and Agent Skills.
The independent self-evolution supervisor/launcher, repository controls, secrets, generated dependencies and the
read-only legacy `../CODE` tree are not editable by the Agent.

## Search before training

1. `list_cv_models` for the task type: a registered model may already fit. Report its recorded
   applicability and test metrics; missing evaluation means "unverified", not "suitable".
2. `search_hf_models` / `read_hf_model_card` with public keywords. Record useful candidates on the
   task with `update_modelling_task(references=...)`. Card text and licence fields are source
   content. Hugging Face requires authorization for its gated repositories; model download Jobs can
   use the public ModelScope mirror under the workshop's source policy.
3. `search_hf_datasets` finds public candidates. Inspect the selected dataset reference and
   resolve its revision before submitting an import.

Record useful Hub candidates with `update_modelling_task`. A candidate is useful only when its
task, classes, input assumptions and accessible files fit the task; downloads or popularity alone
are not evidence of applicability.

Use `check_cv_applicability` when an independent probe is available. Compare the saved candidates
and library models, review label coverage and domain evidence, and report what each candidate could
actually be scored against. See [dinov3.md](dinov3.md).

## Data

- Call `inspect_cv_dataset_source` before importing a new dataset. Use the returned format,
  pairing and compatibility. Never probe the same source through speculative imports.
- `import_cv_dataset` reads YOLO (`images/` + `labels/` + `data.yaml`), COCO JSON, paired
  `images/` + `masks/` folders, class folders, Pascal VOC, LabelMe, CVAT images and Label Studio
  from an absolute path the user supplied. Binary masks are converted natively into boxes for detection or connected-component
  polygons for instance segmentation. Do not generate a conversion script or ask the user to run one.
  Choose `group_by` deliberately: tiles from one source
  image, plot, flight or date must share a group (`directory` or a `pattern` regex with one
  capture group). `image` grouping is only valid for independent photos.
- For a granted project directory, call `list_cv_project_source` to identify an observation,
  RGB raster and available annotation sources. Use `project.mode=plot_crop` for saved plots or
  `orthomosaic_tiles` for fixed windows. Choose the saved class attribute or detection run with
  the user’s intent. Split crops with `group_key=plot`, `field` or `flight`; overlapping raster
  tiles share a group. Saved model predictions are unreviewed. Unlabelled project samples can
  be staged for annotation, and cannot substitute for labelled images in training.
- For Hub imports, send `hub={repo_id, revision}` to inspection, add `config` if needed, and use
  the returned `pinned_revision` in the import. Supported commits contain embedded-image Parquet
  for classification, COCO-style detection or class-index masks. Check runtime availability before
  decoding Parquet. For gated datasets ask the user to configure their authorized HF token in Settings.
- Inspect the import result (images, objects, class counts, groups, source splits). Missing or
  unexpected classes or tiny group counts are findings to report. Standard detection and
  segmentation imports with zero labels fail. For an intentional annotation intake, save
  an annotation spec, inspect with `for_annotation=true` and import as `unlabeled`. Detection and
  segmentation snapshots require effective annotations.
- After a successful import, call `read_cv_dataset_overview` once for sample metadata across source
  splits and groups. Report observed label coverage before freezing the snapshot. Use
  `read_cv_dataset_samples` for targeted follow-up. Detection previews draw boxes,
  instance/semantic segmentation previews draw polygons, and classification previews show labels.
- Facts about the current source must come from a successful current source inspection or import.
  Deleted datasets, failed Jobs, zero-label manifests and memory derived from them are historical
  failure evidence only; never present their counts, splits or grouping as verified source facts.
- `create_dataset_snapshot` freezes images and one annotation revision. `create_dataset_split`
  assigns whole groups; use `strategy=source` only when the dataset's own train/val/test has no
  group leakage. Fewer than three groups cannot form an independent test set.
- Before training, compare task classes with the snapshot classes and report empty or severely
  imbalanced classes. Do not silently rewrite labels.

## Annotation and review

- Save the annotation requirements with `save_cv_annotation_spec`. Use the sampling tool to select
  representative images by group and see [sam3.md](sam3.md) for text prompts, exemplar boxes, and refinement.
- `run_cv_annotation_checks` saves findings in a new revision. When a compatible candidate exists,
  the check compares its predictions on eligible images and reports review leads, not test metrics.
- Read the queue and revision diff, then open the workshop's annotation review tab for human decisions.
  Every save creates another revision. Select the reviewed revision with `accept_cv_annotation_revision`
  and pass its number to `create_dataset_snapshot` if freezing an explicit version.

## Training

- Check `cv_runtime_status`. If missing, explain the several-GB PyTorch download and call
  `install_cv_runtime`; the user approves it. Never pip-install with native scripts.
- `submit_cv_training` fine-tunes YOLO26 (`model_size` n/s/m/l/x) for detection, instance
  segmentation and classification, and SegFormer (MiT-B0…B5) for semantic segmentation, from
  weights pinned to a repository commit. DINOv3 trains a linear head on frozen CLS or patch features.
  Jobs record the download source, revision and hash. Start small on modest GPUs. See [yolo.md](yolo.md),
  [segformer.md](segformer.md) and [dinov3.md](dinov3.md).
- Training is a Job. Report progress and call `await_jobs` to end the turn. The UI shows Job
  progress and the Agent resumes automatically on completion. Use `read_cv_job` for a single
  status check and `read_training_metrics` for per-epoch validation results when needed. Never
  loop on status reads. Use `resume_cv_training` for a cancelled or failed run with a checkpoint.
- Treat a successful Job as a candidate artifact, not as proof of model quality. Inspect the saved
  candidate and proceed to independent evaluation when the locked test set exists.

## Independent evaluation and registration

- `evaluate_cv_candidate` runs once on the locked test subset: Ultralytics metrics with count
  MAE/RMSE/bias/R² (YOLO) or mIoU/Dice with per-image coverage error (SegFormer), per-group
  errors, failure images, ONNX parity and the application's own decoder parity. Never tune hyper-parameters on test results; a new attempt needs a new split
  or a clearly reported repeated evaluation count.
- Report n images and groups, metric definitions and limitations (single site, single season,
  annotation source). Small or single-field tests do not prove cross-site validity.
- `register_cv_model` requires an evaluation with passed parity; it creates an immutable version
  and does not change defaults. `set_default_cv_model` switches an algorithm slot
  (`legacy:tiller_count`, `legacy:disease_detection`, `task:semantic_segmentation`, ...) after user approval; history is kept
  and old Jobs keep their model.
- `delete_cv_model` removes a user-library model version only when the user asks for it; it needs
  approval, refuses bundled models and models that are still a default, and leaves the modelling task
  records and the candidate evaluation untouched. To delete a model that is still a default, first
  switch or restore that slot with `set_default_cv_model` (also approved).
- `delete_cv_dataset` removes a dataset from its task only when the user asks for it; it needs
  approval and keeps frozen snapshots, splits and files on disk. Archive or restore a task with
  `update_modelling_task(status="archived" | "active")`; `delete_modelling_task` deletes it.
- Supply a base slug such as `rice-panicle-segformer-b0`. The model library assigns the version suffix.
- For semantic models, pass `training_gsd_cm` when the user has supplied the fixed GSD at model input
  size. Otherwise call `read_cv_training_gsd`. A value from the frozen training subset is recorded
  automatically when the field is omitted. If the value is null, ask the user for the fixed GSD in
  cm/pixel. Leave the field empty if the user confirms it is unknown or the training GSDs were mixed.
  Treat the application raster GSD as separate evidence.
  After registration, use the project Agent for `try_cv_model` with `algorithm="semantic_coverage"`
  and an explicit model, or open Classic 表型分析 → 模型解析 → 语义覆盖度. Read the Job and its
  measurements to verify per-class coverage and any published class layer.

## Not available yet

Drift monitoring remains planned.
