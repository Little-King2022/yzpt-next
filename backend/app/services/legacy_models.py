from __future__ import annotations

from ..core import UserError
from ..db import Workspace
from ..legacy_models.catalog import ALGORITHMS, SEMANTIC_SLOT, catalog
from ..legacy_models.schemas import LegacyModelRequest
from ..model_library import default_model, resolve, task_compatible
from ..phenotyping.schemas import MeasurementRequest
from ..plots import Plots
from .phenotyping import prepare_measurement, publish_measurements

__all__ = ["catalog", "prepare", "submit", "publish"]


def prepare(workspace: Workspace, plots: Plots, body: LegacyModelRequest) -> dict:
    """Reuse RGB semantics, saved geometry and input version guards from the common service."""
    shared = prepare_measurement(workspace, plots, MeasurementRequest(
        observation_id=body.observation_id, dataset_id=body.dataset_id, algorithms=["coverage"],
        plot_ids=body.plot_ids, band_map=body.band_map, min_valid_pixels=body.min_valid_pixels),
        whole_raster=body.whole_raster)
    semantic = body.algorithm == "semantic_coverage"
    excluded = {"confidence", "iou"} if semantic else {"whole_raster", "class_raster", "tile_overlap"}
    params = body.model_dump(exclude=excluded) | {
        key: value for key, value in shared.items() if key.startswith("_")}
    params["band_map"] = shared["band_map"]
    algorithm = ALGORITHMS[body.algorithm]
    if semantic or algorithm["model_id"]:
        # Explicit trial model, else the tracked user default (D-50), else the bundled model.
        slot = SEMANTIC_SLOT if semantic else f"legacy:{body.algorithm}"
        model_id = body.model_id or default_model(slot) or algorithm["model_id"]
        if model_id is None:
            raise UserError("请选择已注册的语义分割模型，或在模型工坊设置默认模型", "model_required")
        model = resolve(model_id)
        if not task_compatible(model.task, algorithm["task"]):
            raise UserError("模型任务与算法不一致", "model_task_mismatch")
        if semantic:
            from ..legacy_models.semantic import supports_model

            if not supports_model(model):
                raise UserError("该模型未注册或不符合语义分割 ONNX 输入输出约定", "invalid_semantic_model")
        params["_model"] = model.model_dump(exclude={"path", "scope", "available"})
        params["model_id"] = model.id
        params["_requested_device"] = body.device
        if body.device == "auto":
            from ..runtime import gpu_info

            gpu = gpu_info()
            params["device"] = "cuda:0" if gpu["available"] else "cpu"
            if not gpu["available"]:
                params["_device_fallback_reason"] = gpu.get("reason") or "CUDA 不可用，已使用 CPU"
    elif body.model_id:
        raise UserError("灰度阈值法不使用模型", "invalid_model")
    else:
        params["device"] = "cpu"
    return params


def submit(workspace: Workspace, jobs, plots: Plots, body: LegacyModelRequest, *,
           operation_key: str | None = None, owner_run_id: str | None = None,
           request_hash: str | None = None, observation_revision: str | None = None,
           dataset_revision: str | None = None, plot_revision: int | None = None) -> dict:
    with workspace.lock:
        observation = workspace.get("observation", body.observation_id)
        if observation_revision is not None and observation["updated_at"] != observation_revision:
            raise UserError("观测版本已改变", "revision_conflict", 409)
        if dataset_revision is not None and workspace.get("dataset", body.dataset_id)[
            "updated_at"] != dataset_revision:
            raise UserError("影像版本已改变", "revision_conflict", 409)
        if plot_revision is not None and plots.revision(body.observation_id) != plot_revision:
            raise UserError("小区版本已改变", "revision_conflict", 409)
        params = prepare(workspace, plots, body)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("legacy_models", body.name or ALGORITHMS[body.algorithm]["name"],
                           params, operation_key=operation_key, owner_run_id=owner_run_id)


def publish(workspace, session, job_id: str, job_data: dict, payload: dict) -> None:
    publish_measurements(workspace, session, job_id, job_data, payload)


publish_legacy_models = publish
