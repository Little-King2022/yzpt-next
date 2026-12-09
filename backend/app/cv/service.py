"""Model-workshop domain services shared by REST, the CV Agent, the bridge and MCP (D-46/48)."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from statistics import median

from ..agent.repository import payload_hash
from ..core import UserError, now, uid
from ..db import Entity, Workspace
from ..jobs import job_by_operation
from . import dataset as cv_dataset
from . import runtime
from .embeddings import DEFAULT_REPO, DINOV3_HYPERPARAMETERS
from .schemas import (
    ALLOWED_HYPERPARAMETERS,
    SEGFORMER_BASES,
    SEGFORMER_HYPERPARAMETERS,
    DatasetImportRequest,
    DatasetInspectRequest,
    DatasetSourceInspection,
    DefaultModelRequest,
    EvaluationRequest,
    RegisterRequest,
    ResumeRequest,
    SnapshotRequest,
    SplitRequest,
    TrainingRequest,
)
from .workspace import ModelOpsWorkspace

BASE_SUFFIX = {"object_detection": "", "instance_segmentation": "-seg", "image_classification": "-cls"}
PARITY_MAP_DELTA = 0.02


def root(ws: Workspace) -> Path:
    if isinstance(ws, ModelOpsWorkspace):
        ws.ensure()
    return ws.require()


def active_task(ws: Workspace, task_id: str) -> dict:
    task = ws.get("cv_task", task_id)
    if task["data"].get("status") == "archived":
        raise UserError("建模任务已归档", "cv_task_archived", 409)
    return task


def _devices(requested: str) -> tuple[str, str]:
    """(Job slot device, runner device). Only CUDA takes the shared GPU slot."""
    status = runtime.require_installed()
    if requested == "cuda:0" and not status.cuda_available:
        raise UserError("训练运行时没有可用的 CUDA", "cv_cuda_unavailable", 409)
    if requested == "auto":
        if status.cuda_available:
            return "cuda:0", "0"
        return "cpu", "cpu"
    return requested, "0" if requested == "cuda:0" else "cpu"


# Runtime ------------------------------------------------------------------------------------

def submit_runtime_install(ws: Workspace, jobs, *, operation_key: str | None = None,
                           owner_run_id: str | None = None) -> dict:
    root(ws)
    runtime.find_uv()
    return jobs.submit("cv", "安装训练运行时", {"op": "runtime_install"},
                       operation_key=operation_key, owner_run_id=owner_run_id)


# Datasets -----------------------------------------------------------------------------------

def inspect_source(ws: Workspace, body: DatasetInspectRequest) -> DatasetSourceInspection:
    root(ws)
    task = active_task(ws, body.task_id)
    task_type = task["data"]["task_type"]
    if body.hub:
        from . import hub_dataset

        return DatasetSourceInspection.model_validate(hub_dataset.inspect(ws.settings, body.hub, task_type))
    source = Path(body.path or "")
    if not source.is_absolute():
        raise UserError("请使用数据集目录的绝对路径", "cv_relative_path")
    if body.project:
        from . import project_source

        return DatasetSourceInspection.model_validate(project_source.inspect(source, body.project, task_type))
    return DatasetSourceInspection.model_validate(
        cv_dataset.inspect_source(source, task_type, for_annotation=body.for_annotation),
    )

def submit_import(ws: Workspace, jobs, body: DatasetImportRequest, *, operation_key: str | None = None,
                  owner_run_id: str | None = None) -> dict:
    root(ws)
    request_hash = payload_hash({"op": "import_dataset", "request": body.model_dump()})
    if prior := job_by_operation(ws, operation_key, request_hash):
        return prior
    task = active_task(ws, body.task_id)
    source = None
    if body.path:
        source = Path(body.path)
        if not source.is_absolute():
            raise UserError("请使用数据集目录的绝对路径", "cv_relative_path")
        source = cv_dataset._source_root(source)
    if body.group_pattern:
        try:
            re.compile(body.group_pattern)
        except re.error as error:
            raise UserError("分组规则不是有效的正则表达式", "cv_group_pattern_invalid") from error
    classes = body.classes or task["data"].get("classes") or None
    if body.data_format == "unlabeled":
        from .annotations import read_spec

        spec = read_spec(ws, task["id"])
        if spec is None:
            raise UserError("请先保存标注需求", "cv_annotation_spec_required", 409)
        classes = [item.name for item in spec.classes]
    params = body.model_dump() | {
        "op": "import_dataset", "task_type": task["data"]["task_type"], "path": str(source) if source else None,
        "classes": classes,
        "dataset_id": uid(), "annotation_set_id": uid(),
    }
    params["_agent_request_hash"] = request_hash
    if body.hub:
        from .hub import dataset_info

        if not re.fullmatch(r"[0-9a-f]{40}", body.hub.revision):
            params["hub"]["revision"] = dataset_info(ws.settings, body.hub.repo_id, body.hub.revision).sha
        params["config_directory"] = str(ws.settings.directory)
    return jobs.submit("cv", f"导入数据集 {body.name}", params, operation_key=operation_key,
                       owner_run_id=owner_run_id)


def _revision(ws: Workspace, dataset: dict, number: int | None) -> dict:
    annotation = ws.get("annotation_set", dataset["data"]["annotation_set_id"])
    revisions = annotation["data"]["revisions"]
    number = number or annotation["data"].get("accepted_revision") or annotation["data"]["current_revision"]
    entry = next((item for item in revisions if item["revision"] == number), None)
    if entry is None:
        raise UserError("标注修订不存在", "cv_revision_missing", 404)
    return entry | {"annotation_set_id": annotation["id"]}


def create_snapshot(ws: Workspace, body: SnapshotRequest) -> dict:
    base = root(ws)
    with ws.lock:
        dataset = ws.get("cv_dataset", body.dataset_id)
        task = active_task(ws, dataset["parent_id"])
        revision = _revision(ws, dataset, body.annotation_revision)
        for existing in ws.list("cv_snapshot", task["id"]):
            data = existing["data"]
            if (data["dataset_sha256"] == dataset["data"]["manifest_sha256"]
                    and data["annotation_sha256"] == revision["sha256"]):
                return existing
        manifest = cv_dataset.read_document(base / dataset["data"]["manifest_rel"],
                                            dataset["data"]["manifest_sha256"])
        annotations = cv_dataset.read_document(base / revision["path_rel"], revision["sha256"])
        from .annotations import validate_for_snapshot

        validate_for_snapshot(annotations, allow_imported_project_predictions=(
            manifest.get("format") in {"plot_crop", "orthomosaic_tiles"} and revision["revision"] == 1
        ))
        if annotations["classes"] != task["data"].get("classes") and task["data"].get("classes"):
            missing = set(task["data"]["classes"]) - set(annotations["classes"])
            if missing:
                raise UserError(f"数据集缺少任务类别：{'、'.join(sorted(missing))}", "cv_class_mismatch")
        references = {"dataset_id": dataset["id"], "dataset_sha256": dataset["data"]["manifest_sha256"],
                      "annotation_set_id": revision["annotation_set_id"],
                      "annotation_revision": revision["revision"], "annotation_sha256": revision["sha256"]}
        document = cv_dataset.snapshot_document(manifest, annotations, references)
        identifier = uid()
        relative = f"snapshots/{identifier}.json"
        digest = cv_dataset.write_document(base / relative, document)
        summary = cv_dataset.summarize(document)
        group_keys = [key for key in ("plot", "field", "flight")
                      if all(image["groups"].get(key) for image in document["images"])]
        return ws.add("cv_snapshot", {
            "name": body.name or f"{dataset['name']} r{revision['revision']}",
            "task_type": document["task_type"], "classes": document["classes"], "path_rel": relative,
            "sha256": digest, "group_keys": group_keys, **references, **summary, "created_at": now()},
            task["id"], identifier)


def create_split(ws: Workspace, body: SplitRequest) -> dict:
    base = root(ws)
    with ws.lock:
        snapshot = ws.get("cv_snapshot", body.snapshot_id)
        active_task(ws, snapshot["parent_id"])
        document = cv_dataset.read_document(base / snapshot["data"]["path_rel"], snapshot["data"]["sha256"])
        split = cv_dataset.split_document(document, strategy=body.strategy, ratios=body.ratios,
                                          seed=body.seed, group_key=body.group_key)
        assignment_sha256 = hashlib.sha256(cv_dataset.canonical(split["assignment"])).hexdigest()
        for existing in ws.list("cv_split", snapshot["id"]):
            if existing["data"]["assignment_sha256"] == assignment_sha256:
                return existing
        identifier = uid()
        relative = f"splits/{identifier}.json"
        digest = cv_dataset.write_document(base / relative, split | {"snapshot_sha256": snapshot["data"]["sha256"]})
        return ws.add("cv_split", {
            "name": f"{body.strategy} {'/'.join(str(round(value, 2)) for value in split['ratios'])} s{body.seed}",
            "task_id": snapshot["parent_id"], "snapshot_id": snapshot["id"],
            "snapshot_sha256": snapshot["data"]["sha256"], "strategy": body.strategy,
            "ratios": split["ratios"], "seed": body.seed, "group_key": body.group_key,
            "counts": split["counts"], "group_counts": split["group_counts"], "path_rel": relative,
            "sha256": digest,
            "assignment_sha256": assignment_sha256,
            "test_locked": True, "evaluation_count": 0, "created_at": now()}, snapshot["id"], identifier)


# Training -----------------------------------------------------------------------------------

def run_label(recipe: dict) -> str:
    """Short display name of a training recipe, e.g. ``yolo26n`` or ``segformer-mit-b0``."""
    if recipe.get("family") == "segformer":
        return f"segformer-{str(recipe.get('base_repo') or '').rsplit('/', 1)[-1]}"
    if recipe.get("family") == "dinov3":
        return str(recipe["base_repo"]).rsplit("/", 1)[-1]
    return f"{recipe.get('family', 'yolo')}26{recipe.get('model_size', '')}"


def _family(task_type: str, requested: str | None) -> str:
    family = requested or ("segformer" if task_type == "semantic_segmentation" else "yolo")
    if family == "segformer" and task_type != "semantic_segmentation":
        raise UserError("SegFormer 只用于语义分割任务", "cv_family_task_mismatch")
    if family == "dinov3" and task_type not in {"semantic_segmentation", "image_classification"}:
        raise UserError("DINOv3 头只用于图像分类和语义分割", "cv_family_task_mismatch")
    if family == "yolo" and task_type not in BASE_SUFFIX:
        raise UserError("语义分割任务请使用 SegFormer 底座", "cv_family_task_mismatch")
    return family


def submit_training(ws: Workspace, jobs, body: TrainingRequest, *, operation_key: str | None = None,
                    owner_run_id: str | None = None) -> dict:
    root(ws)
    request_hash = payload_hash({"op": "train", "request": body.model_dump()})
    split = ws.get("cv_split", body.split_id)
    snapshot = ws.get("cv_snapshot", split["data"]["snapshot_id"])
    task = active_task(ws, snapshot["parent_id"])
    if task["data"]["task_type"] != "image_classification" and int(
            snapshot["data"].get("object_count", 0)) <= 0:
        raise UserError("快照没有有效标注，不能训练", "cv_no_annotations", 409)
    if split["data"]["counts"].get("val", 0) == 0:
        raise UserError("验证集为空，无法训练", "cv_empty_val")
    task_type = task["data"]["task_type"]
    family = _family(task_type, body.family)
    allowed = {"segformer": SEGFORMER_HYPERPARAMETERS, "dinov3": DINOV3_HYPERPARAMETERS}.get(
        family, ALLOWED_HYPERPARAMETERS)
    unknown = set(body.hyperparameters) - allowed
    if unknown:
        raise UserError(f"不支持的训练参数：{'、'.join(sorted(unknown))}", "cv_invalid_hyperparameter")
    slot_device, runner_device = _devices(body.device)
    if family == "dinov3":
        from .dinov3_heads import validate_recipe

        validate_recipe(body.model_dump())
        base_repo = body.base_repo or DEFAULT_REPO
        base_file = "model.safetensors"
    elif family == "segformer":
        base_repo = body.base_repo or SEGFORMER_BASES[body.model_size]
        base_file = body.base_file or "pytorch_model.bin"
    else:
        base_repo = body.base_repo or "Ultralytics/YOLO26"
        base_file = body.base_file or f"yolo26{body.model_size}{BASE_SUFFIX[task_type]}.pt"
    recipe = body.model_dump() | {"family": family, "base_repo": base_repo}
    training_run_id = uid()
    params = {
        "op": "train", "task_id": task["id"], "task_type": task_type,
        "classes": snapshot["data"]["classes"], "split_id": split["id"],
        "split_rel": split["data"]["path_rel"], "split_sha256": split["data"]["sha256"],
        "snapshot_id": snapshot["id"], "snapshot_rel": snapshot["data"]["path_rel"],
        "snapshot_sha256": snapshot["data"]["sha256"], "training_run_id": training_run_id,
        "base_file": base_file, "recipe": recipe, "device": slot_device,
        "runner_device": runner_device,
    }
    params["_agent_request_hash"] = request_hash
    with ws.lock:
        job = jobs.submit("cv", f"训练 {task['name']}", params, operation_key=operation_key,
                          owner_run_id=owner_run_id)
        existing = next((item for item in ws.list("cv_training_run", task["id"])
                         if job["id"] in item["data"].get("job_ids", [])), None)
        if existing is None:
            run_id = job["params"]["training_run_id"]
            ws.add("cv_training_run", {
                "name": f"{run_label(recipe)} {body.epochs}e", "job_id": job["id"],
                "job_ids": [job["id"]], "split_id": split["id"], "snapshot_id": snapshot["id"],
                "family": family, "base_repo": base_repo, "base_file": base_file,
                "recipe": recipe, "run_rel": f"runs/{run_id}", "created_at": now()},
                task["id"], run_id)
    return job


def submit_resume(ws: Workspace, jobs, body: ResumeRequest, *, operation_key: str | None = None,
                  owner_run_id: str | None = None) -> dict:
    base = root(ws)
    request_hash = payload_hash({"op": "resume", "request": body.model_dump()})
    if prior := job_by_operation(ws, operation_key, request_hash):
        return record_resumed_job(ws, prior)
    run = ws.get("cv_training_run", body.training_run_id)
    task = active_task(ws, run["parent_id"])
    previous = ws.get("job", run["data"]["job_id"])["data"]
    if previous["state"] in {"queued", "running"}:
        raise UserError("训练仍在运行", "cv_training_running", 409)
    if previous["state"] == "succeeded":
        raise UserError("训练已完成，不能续训", "cv_training_finished", 409)
    if not (base / run["data"]["run_rel"] / "train" / "weights" / "last.pt").is_file():
        raise UserError("没有可续训的检查点", "cv_checkpoint_missing", 409)
    split = ws.get("cv_split", run["data"]["split_id"])
    snapshot = ws.get("cv_snapshot", run["data"]["snapshot_id"])
    slot_device, runner_device = _devices(run["data"]["recipe"].get("device", "auto"))
    params = dict(previous["params"])
    params = {key: value for key, value in params.items() if not key.startswith("_")} | {
        "resume": True, "resumed_from_job_id": previous["id"], "device": slot_device,
        "runner_device": runner_device, "split_sha256": split["data"]["sha256"],
        "snapshot_sha256": snapshot["data"]["sha256"]}
    params["_agent_request_hash"] = request_hash
    with ws.lock:
        job = jobs.submit("cv", f"续训 {task['name']}", params, operation_key=operation_key,
                          owner_run_id=owner_run_id)
        return record_resumed_job(ws, job)


def record_resumed_job(ws: Workspace, job: dict) -> dict:
    with ws.lock:
        identifier = job["params"]["training_run_id"]
        current = ws.get("cv_training_run", identifier)
        if job["id"] not in current["data"].get("job_ids", []):
            ws.update("cv_training_run", identifier, {
                "job_id": job["id"], "job_ids": [*current["data"].get("job_ids", []), job["id"]]})
    return job


# Evaluation ---------------------------------------------------------------------------------

def submit_evaluation(ws: Workspace, jobs, body: EvaluationRequest, *, operation_key: str | None = None,
                      owner_run_id: str | None = None) -> dict:
    root(ws)
    request_hash = payload_hash({"op": "evaluate", "request": body.model_dump()})
    if prior := job_by_operation(ws, operation_key, request_hash):
        return prior
    candidate = ws.get("cv_candidate", body.candidate_id)
    task = active_task(ws, candidate["parent_id"])
    split = ws.get("cv_split", candidate["data"]["split_id"])
    snapshot = ws.get("cv_snapshot", split["data"]["snapshot_id"])
    if split["data"]["counts"].get("test", 0) == 0:
        raise UserError("该划分没有测试集", "cv_empty_test", 409)
    slot_device, runner_device = _devices(body.device)
    params = body.model_dump() | {
        "op": "evaluate", "task_id": task["id"], "evaluation_id": uid(),
        "candidate": candidate["data"] | {"id": candidate["id"]}, "split_id": split["id"],
        "split_rel": split["data"]["path_rel"], "split_sha256": split["data"]["sha256"],
        "snapshot_rel": snapshot["data"]["path_rel"], "snapshot_sha256": snapshot["data"]["sha256"],
        "device": slot_device, "runner_device": runner_device,
    }
    params["_agent_request_hash"] = request_hash
    return jobs.submit("cv", f"独立评估 {task['name']}", params, operation_key=operation_key,
                       owner_run_id=owner_run_id)


# Registration and default models ------------------------------------------------------------

def _slug(task: dict, candidate: dict, requested: str | None) -> str:
    if requested:
        return requested
    ascii_name = re.sub(r"[^a-z0-9]+", "-", task["name"].lower()).strip("-")
    kind = {"object_detection": "detect", "instance_segmentation": "seg",
            "image_classification": "cls", "semantic_segmentation": "semseg"}[candidate["data"]["task_type"]]
    return f"{ascii_name or 'workshop'}-{candidate['data'].get('family', 'yolo')}-{kind}"[:54]


def _fixed_training_gsd_cm(snapshot: dict, split: dict, size: list[int]) -> float | None:
    """Report a single GSD only if all model-sized training inputs agree within one percent."""
    distances = []
    for image in snapshot["images"]:
        if split["assignment"].get(image["id"]) != "train":
            continue
        xy = image.get("gsd_xy_m")
        if xy is None:
            scalar = image.get("groups", {}).get("gsd")
            xy = [scalar, scalar]
        if not isinstance(xy, list) or len(xy) != 2 or not all(
            type(value) in {int, float} and math.isfinite(value) and value > 0 for value in xy
        ):
            return None
        distances.extend((100 * xy[0] * image["width"] / size[0],
                          100 * xy[1] * image["height"] / size[1]))
    if distances and math.isclose(min(distances), max(distances), rel_tol=0.01):
        return median(distances)
    return None


def candidate_training_gsd(ws: Workspace, candidate_id: str) -> float | None:
    base = root(ws)
    candidate = ws.get("cv_candidate", candidate_id)["data"]
    if candidate["task_type"] != "semantic_segmentation":
        return None
    snapshot = ws.get("cv_snapshot", candidate["snapshot_id"])["data"]
    split = ws.get("cv_split", candidate["split_id"])["data"]
    if not snapshot.get("path_rel") or not split.get("path_rel"):
        return None
    try:
        images = cv_dataset.read_document(base / snapshot["path_rel"], snapshot["sha256"])
        assignment = cv_dataset.read_document(base / split["path_rel"], split["sha256"])
    except FileNotFoundError:
        return None
    return _fixed_training_gsd_cm(images, assignment, candidate["input_size"])


def register_candidate(ws: Workspace, body: RegisterRequest):
    from .. import model_library

    base = root(ws)
    candidate = ws.get("cv_candidate", body.candidate_id)
    task = active_task(ws, candidate["parent_id"])
    data = candidate["data"]
    if data.get("registered_model_id"):
        return model_library.resolve(data["registered_model_id"])
    evaluations = [item for item in ws.list("cv_evaluation", candidate["id"])
                   if item["data"].get("split_id") == data["split_id"]]
    if not evaluations:
        raise UserError("候选模型尚未在独立测试集上评估", "cv_evaluation_missing", 409)
    evaluation = evaluations[-1]
    parity = evaluation["data"].get("parity", {})
    if not parity.get("passed"):
        raise UserError("ONNX 推理对拍未通过，不能注册", "cv_parity_failed", 409)
    split = ws.get("cv_split", data["split_id"])
    snapshot = ws.get("cv_snapshot", data["snapshot_id"])
    size = data["input_size"][0]
    recipe = data.get("recipe", {})
    family = data.get("family", "yolo")
    if family in {"segformer", "dinov3"}:
        preprocessing = dict(data["preprocessing"])
        repo_name = data["base"]["repo_id"].rsplit("/", 1)[-1]
        architecture = (f"{repo_name}-linear-head" if family == "dinov3" else f"segformer-{repo_name}")
        provenance = {"exporter": "torch.onnx", "runtime": data.get("runtime", {}), "opset": 17}
    else:
        yolo_task = cv_dataset.YOLO_TASK[data["task_type"]]
        if yolo_task == "classify":
            preprocessing = {"type": "resize_shorter_center_crop", "size": size, "mean": [0, 0, 0],
                             "std": [1, 1, 1], "rgb_scale": "uint8 / 255", "output": "probabilities"}
        else:
            preprocessing = {"type": "letterbox", "size": size, "rgb_scale": "uint8 / 255", "padding": 114,
                             "output": data.get("output_format") or "xywh_class_scores"}
        architecture = f"ultralytics-yolo26{recipe.get('model_size', '')}-{yolo_task}"
        provenance = {"exporter": "ultralytics", "runtime": data.get("runtime", {}), "opset": 17}
    applicability = (body.applicability.model_dump(mode="json", exclude_none=True) if body.applicability
                     else {key: value for key, value in task["data"].get("applicability", {}).items() if value})
    metadata_gsd = (candidate_training_gsd(ws, candidate["id"]) if body.training_gsd_cm is None else None)
    training_gsd = body.training_gsd_cm if body.training_gsd_cm is not None else metadata_gsd
    if training_gsd is not None:
        provenance["training_gsd_source"] = "training_snapshot" if metadata_gsd is not None else "explicit"
    with ws.lock:
        existing = ws.get("cv_candidate", candidate["id"])["data"].get("registered_model_id")
        if existing:
            return model_library.resolve(existing)
        identifier = model_library.next_version_id(_slug(task, candidate, body.slug))
        manifest = model_library.ModelManifest(
            id=identifier, name=body.name, version=identifier.rsplit("-v", 1)[-1], task=data["task_type"],
            architecture=architecture,
            file="model.onnx", sha256=data["onnx_sha256"], size_bytes=data["size_bytes"],
            source=f"模型工坊训练：{task['name']}；底座 {data['base']['repo_id']}/{data['base']['filename']}"
                   f"@{data['base']['revision'][:12]}",
            input_size=data["input_size"], classes=data["classes"], confidence=body.confidence, iou=body.iou,
            preprocessing=preprocessing, provenance=provenance, training_gsd_cm=training_gsd,
            family=family, runtime="onnx", status="registered",
            lineage={"task_id": task["id"], "task_name": task["name"], "candidate_id": candidate["id"],
                     "training_run_id": data["training_run_id"], "snapshot_id": snapshot["id"],
                     "snapshot_sha256": snapshot["data"]["sha256"], "split_id": split["id"],
                     "split_sha256": split["data"]["sha256"], "base": data["base"], "recipe": recipe},
            evaluation={"evaluation_id": evaluation["id"], "metrics": evaluation["data"].get("metrics", {}),
                        "counts": evaluation["data"].get("counts"),
                        "coverage": evaluation["data"].get("coverage"), "parity": parity,
                        "test_images": evaluation["data"].get("test_images"),
                        "test_groups": evaluation["data"].get("test_groups")},
            applicability=applicability,
        )
        model = model_library.register(base / data["dir_rel"], manifest)
        ws.update("cv_candidate", candidate["id"], {"registered_model_id": model.id})
        ws.add("model_release", {"name": model.id, "action": "register", "model_id": model.id,
                                 "candidate_id": candidate["id"], "evaluation_id": evaluation["id"],
                                 "at": now()}, task["id"])
    library_changed(ws, "register", model.id)
    return model


def library_changed(ws: Workspace, action: str, model_id: str | None = None, *,
                    slot: str | None = None) -> None:
    """Persist a model-library change on the workshop event log.

    Library files and defaults live outside the workshop database, so a change without a workshop
    record (an imported model, a task already deleted) would otherwise reach no view. REST routes,
    the CV Agent, MCP and project routes all publish through here. The library change has already
    happened, so a failed notification is logged instead of failing the operation."""
    from loguru import logger

    from ..db import RunEvent

    payload = {"operation": "model_library.changed", "kind": "model_library", "id": model_id,
               "action": action} | ({"slot": slot} if slot else {})
    try:
        root(ws)
        with ws.session() as session:
            session.add(RunEvent(data={"schema_version": 1, "at": now(), "type": "domain.changed",
                                       "workspace_id": ws.binding()["workspace_id"], "payload": payload}))
    except Exception:
        logger.exception("Unable to publish the model-library change {}", payload)


def library_model(model_id: str):
    """A library entry by id, including one whose weights are missing."""
    from .. import model_library

    model = next((item for item in model_library.scan(task=None) if item.id == model_id), None)
    if model is None:
        raise UserError("模型不在模型库中", "model_not_found", 404)
    return model


def install_model(ws: Workspace, path: Path):
    """Copy a selected ONNX file into the user library (project auto-label entry)."""
    from .. import model_library

    model = model_library.install(path)
    library_changed(ws, "install", model.id)
    return model


def delete_model(ws: Workspace, model_id: str, reason: str = "") -> dict:
    """Delete a user-library model version and detach its workshop candidate.

    The workshop, the project auto-label dialog, the CV Agent and MCP share this path. A version
    whose weights are missing can still be deleted."""
    from .. import model_library

    root(ws)
    model = library_model(model_id)
    if model.scope != "user":
        raise UserError("随软件提供的模型不可删除", "model_readonly", 403)
    if model_id in model_library.read_defaults()["defaults"].values():
        raise UserError("该模型仍是默认模型，请先切换默认模型", "model_in_use", 409)
    lineage = model.lineage or {}
    task_id = lineage.get("task_id")
    candidate_id = lineage.get("candidate_id")
    with ws.lock:
        model_library.remove(model_id)
        if candidate_id:
            try:
                candidate = ws.get("cv_candidate", candidate_id)
            except UserError:
                candidate = None
            if candidate is not None and candidate["data"].get("registered_model_id") == model_id:
                ws.update("cv_candidate", candidate_id,
                          {"registered_model_id": None, "removed_model_id": model_id})
        if task_id:
            try:
                ws.get("cv_task", task_id)
            except UserError:
                task_id = None
        if task_id:
            ws.add("model_release", {"name": model.name, "action": "remove", "model_id": model_id,
                                     "reason": reason, "at": now()}, task_id)
    library_changed(ws, "remove", model_id)
    return {"deleted": True, "model_id": model_id, "name": model.name, "task_id": task_id}


def slot_task(slot: str) -> str:
    from ..legacy_models.catalog import ALGORITHMS

    kind, _, name = slot.partition(":")
    if kind == "legacy":
        if name not in ALGORITHMS or not ALGORITHMS[name]["model_id"]:
            raise UserError("该算法不使用模型", "cv_invalid_slot")
        return ALGORITHMS[name]["task"]
    return name


def set_default_model(ws: Workspace, body: DefaultModelRequest) -> dict:
    from .. import model_library

    root(ws)
    required = slot_task(body.slot)
    if body.model_id:
        model = model_library.resolve(body.model_id)
        if not model_library.task_compatible(model.task, required):
            raise UserError("模型任务与默认位置不一致", "model_task_mismatch")
        if body.slot == "task:semantic_segmentation":
            from ..legacy_models.semantic import supports_model

            if not supports_model(model):
                raise UserError("该模型未注册或不符合语义分割 ONNX 输入输出约定", "invalid_semantic_model")
    if body.task_id:
        ws.get("cv_task", body.task_id)
    release_id = uid()
    entry = model_library.set_default(body.slot, body.model_id, release_id=release_id, reason=body.reason)
    with ws.lock:
        ws.add("model_release", {"name": body.model_id or "built-in", "action": "set_default",
                                 "slot": body.slot, "model_id": body.model_id,
                                 "previous": entry["previous"], "reason": body.reason, "at": entry["at"]},
               body.task_id, release_id)
    library_changed(ws, "set_default", body.model_id, slot=body.slot)
    return entry


# Publication (Job supervisor, inside its transaction) ----------------------------------------

def _add(session, kind: str, identifier: str, parent_id: str | None, name: str, data: dict) -> None:
    session.add(Entity(id=identifier, kind=kind, parent_id=parent_id, name=name, code="", data=data,
                       created_at=now(), updated_at=now()))
    Workspace.audit(session, "create", identifier, {"kind": kind})


def publish_cv(ws: Workspace, session, job_id: str, job: dict, payload: dict) -> None:
    params = job["params"]
    operation = payload.get("op")
    if operation == "image_study":
        study = payload["study"]
        _add(session, "cv_image_study", study["id"], None, study["name"], study)
    if operation == "import_dataset":
        dataset, annotation = payload["cv_dataset"], payload["annotation"]
        _add(session, "cv_dataset", dataset["id"], params["task_id"], params["name"], dataset | {
            "source_path": params["path"], "group_by": dataset.get("group_by", params["group_by"]),
            "group_pattern": params.get("group_pattern"), "task_type": params["task_type"],
            "annotation_set_id": annotation["id"], "job_id": job_id, "created_at": now()})
        _add(session, "annotation_set", annotation["id"], dataset["id"], params["name"], {
            "current_revision": 1, "revisions": [annotation | {"job_id": job_id, "created_at": now()}]})
    elif operation == "train":
        candidate = payload["candidate"]
        run = session.get(Entity, params["training_run_id"])
        task = session.get(Entity, params["task_id"])
        label = run.name if run is not None and run.name else run_label(params["recipe"])
        name = f"{task.name} · {label}" if task is not None and task.name else label
        _add(session, "cv_candidate", candidate["id"], params["task_id"], name, candidate)
        if run is not None:
            run.data = run.data | {"candidate_ids": [*run.data.get("candidate_ids", []), candidate["id"]],
                                   "val_metrics": candidate.get("val_metrics", {})}
            run.updated_at = now()
    elif operation == "install_example":
        _publish_example(session, job_id, params, payload)
    elif operation == "dinov3_features":
        report = payload["feature_set"]
        _add(session, "cv_feature_set", report["id"], params["task_id"], report["base"]["repo_id"], report)
    elif operation == "applicability":
        report = payload["applicability"]
        _add(session, "cv_applicability", report["id"], params["task_id"], report["verdict"], report)

    elif operation in {"annotation_check", "annotation_sam3"}:
        from .annotation_jobs import publish

        publish(session, params, payload)
    elif operation == "evaluate":
        evaluation = payload["evaluation"]
        candidate = params["candidate"]
        _add(session, "cv_evaluation", evaluation["id"], candidate["id"], f"test {evaluation['test_images']}",
             evaluation | {"job_id": job_id, "task_id": params["task_id"]})
        split = session.get(Entity, params["split_id"])
        if split is not None:
            split.data = split.data | {"evaluation_count": int(split.data.get("evaluation_count", 0)) + 1}
            split.updated_at = now()
        row = session.get(Entity, candidate["id"])
        if row is not None:
            row.data = row.data | {"latest_evaluation_id": evaluation["id"]}
            row.updated_at = now()


def _publish_example(session, job_id: str, params: dict, payload: dict) -> None:
    """Every record of a bundled example appears in one transaction, as ordinary workshop data."""
    from sqlalchemy import select

    example = payload["example"]
    task = payload["task"]
    stamp = now()
    task_id = params["task_id"]
    _add(session, "cv_task", task_id, None, task["name"], {
        "name": task["name"], "task_type": task["task_type"], "classes": task["classes"],
        "description": task["description"], "applicability": task["applicability"],
        "origin": {"example": example["id"], "source": task.get("source", {})},
        "status": "active", "references": [], "conversation_ids": [], "example": example})
    dataset = payload["example_dataset"]
    _add(session, "cv_dataset", params["dataset_id"], task_id, dataset["name"], dataset | {
        "id": params["dataset_id"], "manifest_rel": f"datasets/{params['dataset_id']}/manifest.json",
        "task_type": task["task_type"], "annotation_set_id": params["annotation_set_id"],
        "source_path": None, "job_id": job_id, "example": example["id"], "created_at": stamp})
    annotation = payload["annotation"]
    _add(session, "annotation_set", params["annotation_set_id"], params["dataset_id"], dataset["name"], {
        "current_revision": 1, "revisions": [{
            "id": params["annotation_set_id"], "revision": 1, "source": "import",
            "path_rel": f"annotations/{params['annotation_set_id']}/r0001.json",
            "sha256": annotation["sha256"], "object_count": annotation["object_count"],
            "job_id": job_id, "created_at": stamp}]})
    snapshot = payload["snapshot"]
    _add(session, "cv_snapshot", params["snapshot_id"], task_id, f"{dataset['name']} r1", snapshot | {
        "name": f"{dataset['name']} r1", "task_type": task["task_type"], "classes": task["classes"],
        "path_rel": f"snapshots/{params['snapshot_id']}.json", "created_at": stamp})
    split = payload["split"]
    ratios = "/".join(str(round(value, 2)) for value in split["ratios"])
    _add(session, "cv_split", params["split_id"], params["snapshot_id"],
         f"{split['strategy']} {ratios} s{split['seed']}", split | {
             "name": f"{split['strategy']} {ratios} s{split['seed']}", "task_id": task_id,
             "snapshot_id": params["snapshot_id"], "snapshot_sha256": snapshot["sha256"],
             "path_rel": f"splits/{params['split_id']}.json", "test_locked": True,
             "evaluation_count": 1 if payload.get("evaluation") else 0, "created_at": stamp})
    candidate = payload.get("candidate")
    if candidate:
        recipe = candidate.get("recipe", {})
        _add(session, "cv_training_run", params["training_run_id"], task_id,
             f"{candidate.get('family', 'yolo')}26{recipe.get('model_size', '')} {recipe.get('epochs', '')}e", {
                 "job_id": None, "job_ids": [], "completed": True, "split_id": params["split_id"],
                 "snapshot_id": params["snapshot_id"], "family": candidate.get("family", "yolo"),
                 "base_repo": candidate.get("base", {}).get("repo_id"),
                 "base_file": candidate.get("base", {}).get("filename"), "recipe": recipe,
                 "run_rel": f"runs/{params['training_run_id']}", "candidate_ids": [candidate["id"]],
                 "val_metrics": candidate.get("val_metrics", {}), "example": example["id"],
                 "created_at": stamp})
        evaluation = payload.get("evaluation")
        if evaluation:
            candidate = candidate | {"latest_evaluation_id": evaluation["id"]}
            _add(session, "cv_evaluation", evaluation["id"], candidate["id"],
                 f"test {evaluation.get('test_images')}", evaluation | {"job_id": None, "task_id": task_id})
        _add(session, "cv_candidate", candidate["id"], task_id,
             f"{candidate.get('family', 'yolo')}26{recipe.get('model_size', '')}", candidate)
    record = session.scalars(select(Entity).where(
        Entity.kind == "cv_example", Entity.code == example["id"], Entity.deleted_at.is_(None))).first()
    if record is not None:
        record.data = record.data | {"state": "installed", "task_id": task_id, "version": example["version"],
                                     "updated": stamp}
        record.updated_at = stamp


def active_jobs_for(ws: Workspace, jobs, task_id: str) -> list[dict]:
    return [job for job in jobs.list() if job["state"] in {"queued", "running"}
            and (job.get("params", {}).get("task_id") == task_id)]


def delete_task(ws: Workspace, jobs, task_id: str) -> dict:
    """Soft-delete a task and its records; files stay in the workshop folder (D-29)."""
    from .examples import dismiss

    root(ws)
    with ws.lock:
        task = ws.get("cv_task", task_id)
        if active_jobs_for(ws, jobs, task_id):
            raise UserError("建模任务仍有作业运行，请先取消或等待完成", "cv_task_busy", 409)
        summary = ws.delete("cv_task", task_id, cascade=True)
        dismiss(ws, task)
    return {"deleted": True, "task_id": task_id, "name": task["name"]} | {
        key: value for key, value in summary.items() if key == "deleted"}


def delete_dataset(ws: Workspace, jobs, dataset_id: str) -> dict:
    """Remove a dataset from its task; frozen snapshots and splits keep their own content."""
    root(ws)
    with ws.lock:
        dataset = ws.get("cv_dataset", dataset_id)
        if active_jobs_for(ws, jobs, dataset["parent_id"]):
            raise UserError("建模任务仍有作业运行，请先取消或等待完成", "cv_task_busy", 409)
        ws.delete("cv_dataset", dataset_id, cascade=True)
    return {"deleted": True, "dataset_id": dataset_id, "name": dataset["name"]}
