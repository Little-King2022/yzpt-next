"""Submit and publish annotation Jobs using the shared workspace and worker protocol."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..core import Settings, UserError, inside
from ..db import Entity, ToolEffect, Workspace
from . import annotation_checks, annotations, dataset, hub, runtime, service
from .annotation_schemas import AnnotationCheckRequest, SamAnnotationRequest

SAM3_REPO = "facebook/sam3"
SAM3_REVISION = "3c879f39826c281e95690f02c7821c4de09afae7"
SAM3_WEIGHTS = "model.safetensors"
SAM3_SHA256 = "6d06f0a5f84e435071fe6603e61d0b4cc7b40e0d39d487cfd4d67d8cc11cc14a"
SAM3_FILES = (
    "config.json",
    "processor_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "merges.txt",
    "vocab.json",
)


def sam_access(settings: Settings) -> None:
    hub.require_file_access(settings, SAM3_REPO, SAM3_WEIGHTS, SAM3_REVISION)


def _job_context(ws: Workspace, dataset_id: str, revision: int) -> tuple[dict, dict, dict, dict]:
    record, annotation = annotations.records(ws, dataset_id)
    task = service.active_task(ws, record["parent_id"])
    parent = annotations.require_head(annotation, revision)
    return record, annotation, task, parent


def _params(record: dict, annotation: dict, task: dict, parent: dict) -> dict:
    return {
        "task_id": task["id"],
        "dataset_id": record["id"],
        "annotation_set_id": annotation["id"],
        "manifest_rel": record["data"]["manifest_rel"],
        "manifest_sha256": record["data"]["manifest_sha256"],
        "parent": parent,
    }


def _request_hash(op: str, dataset_id: str, request: dict) -> str:
    return hashlib.sha256(
        dataset.canonical({"op": op, "dataset_id": dataset_id, "request": request})
    ).hexdigest()


def _prior_job(ws: Workspace, key: str | None, request_hash: str) -> dict | None:
    if key is None:
        return None
    with ws.session() as session:
        effect = session.get(ToolEffect, key)
        if effect is None:
            return None
        job = session.get(Entity, effect.job_id)
        if job is None or job.data["params"].get("_agent_request_hash") != request_hash:
            raise UserError("操作编号已用于不同任务参数", "operation_conflict", 409)
        return job.data


def _locked_test_hashes(ws: Workspace, task_id: str) -> set[str]:
    protected = set()
    for snapshot in ws.list("cv_snapshot", task_id):
        test_ids = set()
        for split in ws.list("cv_split", snapshot["id"]):
            info = split["data"]
            if info.get("test_locked"):
                document = dataset.read_document(ws.require() / info["path_rel"], info["sha256"])
                test_ids.update(
                    key for key, subset in document["assignment"].items() if subset == "test"
                )
        if test_ids:
            info = snapshot["data"]
            document = dataset.read_document(ws.require() / info["path_rel"], info["sha256"])
            protected.update(
                image["sha256"] for image in document["images"] if image["id"] in test_ids
            )
    return protected


def submit_checks(
    ws: Workspace, jobs, dataset_id: str, body: AnnotationCheckRequest, **effect
) -> dict:
    service.root(ws)
    operation = "annotation_check"
    options = body.model_dump()
    request_hash = _request_hash(operation, dataset_id, options)
    with ws.lock:
        if prior := _prior_job(ws, effect.get("operation_key"), request_hash):
            return prior
        record, annotation, task, parent = _job_context(ws, dataset_id, body.base_revision)
        saved = annotations.read_revision(ws, parent)
        candidate = None
        if body.candidate_id:
            candidate = ws.get("cv_candidate", body.candidate_id)
            if candidate["parent_id"] != task["id"]:
                raise UserError("候选模型不属于该建模任务", "cv_candidate_mismatch", 409)
        elif body.compare_candidate:
            candidates = ws.list("cv_candidate", task["id"])
            candidate = next(
                (
                    item
                    for item in reversed(candidates)
                    if item["data"].get("task_type") == saved["task_type"]
                    and set(item["data"].get("classes", [])) == set(saved["classes"])
                ),
                None,
            )
        if candidate and (
            candidate["data"].get("task_type") != saved["task_type"]
            or set(candidate["data"].get("classes", [])) != set(saved["classes"])
        ):
            raise UserError("候选模型的任务类型或类别与标注不一致", "cv_candidate_mismatch", 409)
        images = annotations.manifest(ws, record)["images"]
        protected = _locked_test_hashes(ws, task["id"]) if candidate else set()
        excluded = [
            image["id"]
            for image in images
            if image["sha256"] in protected or image["groups"].get("source_split") == "test"
        ]
        return jobs.submit(
            "cv",
            "检查标注",
            _params(record, annotation, task, parent)
            | {
                "op": operation,
                "options": options,
                "_agent_request_hash": request_hash,
                "_candidate": (candidate["data"] | {"id": candidate["id"]}) if candidate else None,
                "_excluded_predictions": excluded,
            },
            **effect,
        )


def submit_sam(
    ws: Workspace, jobs, dataset_id: str, body: SamAnnotationRequest, *, approved: bool, **effect
) -> dict:
    if not approved:
        raise UserError("请先确认 SAM 3 权重下载和 GPU 使用", "cv_sam3_approval_required", 409)
    service.root(ws)
    operation = "annotation_sam3"
    request = body.model_dump(exclude={"approved"})
    request_hash = _request_hash(operation, dataset_id, request)
    with ws.lock:
        if prior := _prior_job(ws, effect.get("operation_key"), request_hash):
            return prior
        record, annotation, task, parent = _job_context(ws, dataset_id, body.base_revision)
        spec = annotations.read_spec(ws, task["id"])
        if spec is None:
            raise UserError("请先保存标注需求", "cv_annotation_spec_required", 409)
        saved = annotations.read_revision(ws, parent)
        if spec.geometry == "class":
            raise UserError("SAM 3 预标注适用于检测和分割", "cv_sam3_geometry", 409)
        classes = annotations.review_classes(saved["classes"], spec)
        if body.mode == "prelabel":
            missing = [item.name for item in spec.classes if item.prompt is None]
            if missing:
                raise UserError(
                    f"请为这些类别填写 SAM 3 英文提示：{'、'.join(missing)}",
                    "cv_sam3_prompt_required",
                    409,
                )
        images = annotations.manifest(ws, record)["images"]
        by_id = {image["id"]: image for image in images}
        protected = _locked_test_hashes(ws, task["id"])
        eligible = {
            image["id"]: image
            for image in images
            if image["sha256"] not in protected and image["groups"].get("source_split") != "test"
        }
        requested = list(dict.fromkeys(body.image_ids))
        if any(image_id not in by_id for image_id in requested):
            raise UserError("待标注图像不属于当前数据集", "cv_sam3_sample_invalid", 409)
        selected = (
            [image_id for image_id in requested if image_id in eligible]
            if requested
            else [
                image["id"]
                for image in annotations.stratified(list(eligible.values()), body.sample)[:100]
            ]
        )
        if not selected:
            raise UserError("仅能预标注数据集内未锁定为测试集的图像", "cv_sam3_sample_invalid", 409)
        for prompt in body.exemplars:
            image = by_id.get(prompt.image_id)
            if (
                image is None
                or prompt.image_id not in selected
                or prompt.class_id >= len(classes)
            ):
                raise UserError("示例框需要绑定到所选图像和类别", "cv_sam3_exemplar_invalid")
            x, y, w, h = prompt.bbox
            if (
                x < 0
                or y < 0
                or w <= 0
                or h <= 0
                or x + w > image["width"]
                or y + h > image["height"]
            ):
                raise UserError("示例框超出图像范围", "cv_sam3_exemplar_invalid")
        return jobs.submit(
            "cv",
            "SAM 3 预标注" if body.mode == "prelabel" else "SAM 3 掩膜精修",
            _params(record, annotation, task, parent)
            | {
                "op": operation,
                "device": "cuda:0",
                "image_ids": selected,
                "skipped_test_images": len(requested) - len(selected) if requested else 0,
                "spec": spec.model_dump(),
                "classes": classes,
                "request": request,
                "_agent_request_hash": request_hash,
            },
            **effect,
        )


def _load(root: Path, params: dict) -> tuple[dict, dict]:
    parent = params["parent"]
    return (
        dataset.read_document(root / params["manifest_rel"], params["manifest_sha256"]),
        dataset.read_document(root / parent["path_rel"], parent["sha256"]),
    )


def _stage(root: Path, params: dict, document: dict, summary: dict) -> dict:
    job_id = params["_job_id"]
    stage = f"cache/{job_id}/annotation.json"
    relative = f"annotations/{params['annotation_set_id']}/{job_id}.json"
    digest = dataset.write_document(root / stage, document)
    record = annotations.revision_record(document, relative, digest, job_id=job_id)
    return {
        "op": params["op"],
        "staged": {stage: relative},
        "annotation_revision": record,
        "summary": summary
        | {"annotation_revision": record["revision"], "sha256": record["sha256"]},
    }


def publish(session, params: dict, result: dict) -> None:
    row = session.get(Entity, params["annotation_set_id"])
    if row is None or row.deleted_at is not None:
        raise UserError("标注集已删除", "cv_revision_missing", 409)
    annotations.require_head({"data": row.data}, params["parent"]["revision"])
    annotations.publish_revision(session, row, result["annotation_revision"])


def checks(root: Path, params: dict, progress, cancel) -> dict:
    from .annotation_predictions import predictor

    manifest, previous = _load(root, params)
    options = params["options"]
    candidate = params["_candidate"]
    predict = (
        predictor(root, candidate, previous["classes"], options["model_confidence"])
        if candidate
        else None
    )
    excluded = set(params["_excluded_predictions"])
    by_image = {item["image_id"]: item for item in previous["items"]}
    issues, items = [], []
    compared = 0
    for index, image in enumerate(manifest["images"], 1):
        if cancel.is_set():
            raise UserError("已取消", "cancelled")
        identifier = image["id"]
        item = by_image.get(identifier, {"image_id": identifier, "objects": []})
        found = list(annotation_checks.check_image(image, item, options))
        if predict and identifier not in excluded:
            predictions = predict(image)
            if previous["task_type"] == "image_classification":
                label = item.get("label")
                if predictions and predictions[0]["class_id"] != label:
                    found.append(
                        {"code": "model_false_positive", "image_id": identifier, **predictions[0]}
                    )
                    if label is not None:
                        found.append(
                            {
                                "code": "model_miss",
                                "image_id": identifier,
                                "object_ids": [
                                    obj["id"]
                                    for obj in annotations.objects(item)
                                    if obj["review"] != "rejected"
                                ],
                                "class_id": label,
                            }
                        )
            else:
                found.extend(
                    annotation_checks.disagreement(image, item, predictions, options["model_iou"])
                )
            compared += 1
        issues.extend(found)
        flagged = {key for issue in found for key in issue.get("object_ids", [])}
        updated = []
        for obj in annotations.objects(item):
            if obj["id"] in flagged:
                obj = obj | {
                    "review": "flagged",
                    "review_before_check": obj.get("review_before_check", obj["review"]),
                }
            elif obj["review"] == "flagged" and "review_before_check" in obj:
                obj = obj | {"review": obj["review_before_check"]}
                obj.pop("review_before_check")
            updated.append(obj)
        items.append(item | {"objects": updated} if "objects" in item or flagged else item)
        if index % 10 == 0 or index == len(manifest["images"]):
            progress(
                0.05 + 0.9 * index / len(manifest["images"]),
                f"检查标注 {index}/{len(manifest['images'])}",
            )
    document = annotations.revision_document(
        previous,
        params["parent"],
        "model" if candidate else "human",
        "check",
        items=items,
        issues=issues,
        check_options=options,
        candidate_id=candidate["id"] if candidate else None,
    )
    return _stage(
        root,
        params,
        document,
        {
            "checked_images": len(manifest["images"]),
            "issues": len(issues),
            "compared_images": compared,
            "candidate_id": candidate["id"] if candidate else None,
        },
    )


def _install_sam(settings: Settings, progress, cancel) -> tuple[Path, dict]:
    if not runtime.require_installed().cuda_available:
        raise UserError("SAM 3 需要可用的 CUDA 训练运行时", "cv_cuda_unavailable", 409)
    weights = hub.download(
        settings,
        SAM3_REPO,
        SAM3_WEIGHTS,
        progress=lambda value, message: progress(value * 0.21, message),
        cancel=cancel,
    )
    if weights.sha256 != SAM3_SHA256:
        raise UserError("SAM 3 权重校验值不匹配", "hub_hash_mismatch", 409)
    model = Path(weights.path).parent
    for filename in SAM3_FILES:
        file = hub.download(
            settings, SAM3_REPO, filename, weights.revision, cancel=cancel, source=weights.source
        )
        if (
            file.source != weights.source
            or file.revision != weights.revision
            or Path(file.path).parent != model
        ):
            raise UserError(
                "SAM 3 文件来自不同版本，请检查模型来源设置", "cv_sam3_revision_mismatch", 409
            )
    return model, {
        "repo_id": SAM3_REPO,
        "revision": weights.revision,
        "sha256": weights.sha256,
        "source": weights.source,
    }


def sam(root: Path, params: dict, progress, cancel) -> dict:
    from .sam3_geometry import import_proposals

    settings = Settings()
    manifest, previous = _load(root, params)
    previous = previous | {"classes": params.get("classes", previous["classes"])}
    selected = set(params["image_ids"])
    request = params["request"]
    by_item = {item["image_id"]: item for item in previous["items"]}
    images = []
    for image in manifest["images"]:
        if image["id"] not in selected:
            continue
        boxes = [
            obj
            for obj in annotations.objects(by_item.get(image["id"], {}))
            if obj.get("bbox")
            and not obj.get("polygon")
            and not obj.get("mask")
            and obj["review"] != "rejected"
        ]
        if request["mode"] == "prelabel" or boxes:
            images.append(
                {
                    "id": image["id"],
                    "path": str(inside(root, root / image["blob"])),
                    "width": image["width"],
                    "height": image["height"],
                    "boxes": boxes,
                }
            )
    if not images:
        raise UserError("所选图像没有可精修的框", "cv_sam3_no_boxes", 409)
    model, provenance = _install_sam(settings, progress, cancel)
    stage = root / "cache" / params["_job_id"] / "sam3"
    options = {
        **request,
        "images": images,
        "model": str(model),
        "classes": previous["classes"],
        "spec": params["spec"],
        "output": str(stage / "proposals.json"),
    }
    result = runtime.run_operation(
        "sam3_annotation",
        options,
        stage,
        cancel=cancel,
        on_message=lambda msg: (
            progress(0.23 + 0.69 * msg["value"], msg["message"])
            if msg["type"] == "progress"
            else None
        ),
        timeout_seconds=3600,
    )
    proposals = dataset.read_document(stage / "proposals.json")
    items, count, changed = import_proposals(
        root, manifest, previous, proposals, request["mode"], cancel=cancel
    )
    if cancel.is_set():
        raise UserError("已取消", "cancelled")
    image_seconds = result["image_seconds"]
    inference_seconds = sum(image_seconds)
    provenance |= {
        "mode": request["mode"],
        "spec": params["spec"],
        "request": request,
        "images": [image["id"] for image in images],
        "torch_peak_bytes": result.get("torch_peak_bytes"),
        "image_seconds": image_seconds,
    }
    document = annotations.revision_document(
        previous,
        params["parent"],
        "sam3",
        request["mode"],
        items=items,
        sam3=provenance,
        issues=[issue for issue in previous.get("issues", []) if issue["image_id"] not in changed],
    )
    return _stage(
        root,
        params,
        document,
        {
            "processed_images": len(images),
            "proposals": count,
            "changed_images": len(changed),
            "skipped_test_images": params["skipped_test_images"],
            "model_source": provenance["source"],
            "model_revision": provenance["revision"],
            "torch_peak_bytes": result.get("torch_peak_bytes"),
            "inference_seconds": inference_seconds,
            "seconds_per_image": inference_seconds / len(images),
        },
    )
