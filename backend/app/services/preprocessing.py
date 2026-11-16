from __future__ import annotations

from ..core import Access, UserError, inside
from ..db import Workspace
from ..jobs import Jobs
from ..plots import Plots
from ..preprocess.tools import Request


def _submit_preprocessing(
    workspace: Workspace, jobs: Jobs, access: Access, plots: Plots, body: Request,
    *, operation_key: str | None = None, owner_run_id: str | None = None,
    request_hash: str | None = None,
) -> dict:
    """The single preprocessing boundary shared by Classic, Agent and MCP adapters."""
    ws = workspace
    params = body.params.model_dump()
    observation = ws.get("observation", params["observation_id"])
    target = ws.get("observation", params.get("target_observation_id") or observation["id"])
    if target["parent_id"] != observation["parent_id"]:
        raise UserError("目标观测须属于同一实验", "experiment_mismatch")
    for item in params["inputs"]:
        if item.get("dataset_id"):
            dataset = ws.get("dataset", item["dataset_id"])
            if dataset["data"].get("kind") != "raster" or dataset["parent_id"] != observation["id"]:
                raise UserError("须选择当前观测的栅格数据集", "invalid_input")
            item.update(path_rel=dataset["data"]["path_rel"], name=dataset["name"])
        else:
            if params["tool"] != "convert":
                raise UserError("该工具须选择工作区数据集", "invalid_input")
            access.selected(item["path"])
    if params["tool"] == "convert":
        directory = access.selected(params["output_directory"])
        if not directory.is_dir() or directory.is_relative_to(ws.require()):
            raise UserError("输出须为工作区外的文件夹", "invalid_output_directory")
    if params["tool"] in ("plot_split", "clip"):
        params["_plots"] = plots.collection(observation["id"])
        if params.get("mask_path"):
            access.selected(params["mask_path"])
        if params.get("vector_dataset_id"):
            vector = ws.get("dataset", params["vector_dataset_id"])
            if vector["data"]["kind"] != "vector":
                raise UserError("须选择矢量掩膜", "invalid_mask")
            params["mask_path"] = str(inside(ws.require(), vector["data"]["path_rel"]))
    if params["tool"] == "standardize":
        sensor = ws.get("sensor", observation["data"]["sensor_profile_id"])
        params["_naming"] = {
            "observation": observation["name"], "date": observation["data"]["observed_at"][:10],
            "sensor": sensor["name"],
        }
    if params.get("sensor_profile_id"):
        params["_sensor_bands"] = ws.get("sensor", params["sensor_profile_id"])["data"]["bands"]
    titles = {
        "convert": "格式转换", "standardize": "标准统一", "mosaic": "田块拼接",
        "plot_split": "小区分割", "clip": "影像裁剪", "reproject": "投影转换",
        "resample": "重采样", "stack": "数据合成",
    }
    if request_hash:
        params["_agent_request_hash"] = request_hash
    options = {}
    if operation_key is not None:
        options["operation_key"] = operation_key
    if owner_run_id is not None:
        options["owner_run_id"] = owner_run_id
    return jobs.submit("preprocess", titles[params["tool"]], params, **options)


def validate_preprocessing_revisions(
    workspace: Workspace, body: Request, observation_revision: str,
    dataset_revisions: dict[str, str], plot_revision: int | None = None,
) -> None:
    observation = workspace.get("observation", body.params.observation_id)
    if observation["updated_at"] != observation_revision:
        raise UserError("观测版本已改变", "revision_conflict", 409)
    if body.params.tool in {"clip", "plot_split"} and (
        observation["data"].get("plot_revision", 0) != plot_revision
    ):
        raise UserError("小区版本已改变", "revision_conflict", 409)
    for item in body.params.inputs:
        if item.dataset_id and workspace.get("dataset", item.dataset_id)["updated_at"] != (
            dataset_revisions.get(item.dataset_id)
        ):
            raise UserError("输入数据版本已改变", "revision_conflict", 409)


def submit_preprocessing(
    workspace: Workspace, jobs: Jobs, access: Access, plots: Plots, body: Request,
    *, operation_key: str | None = None, owner_run_id: str | None = None,
    request_hash: str | None = None, observation_revision: str | None = None,
    dataset_revisions: dict[str, str] | None = None, plot_revision: int | None = None,
) -> dict:
    with workspace.lock:
        if observation_revision is not None:
            validate_preprocessing_revisions(
                workspace, body, observation_revision, dataset_revisions or {}, plot_revision,
            )
        return _submit_preprocessing(
            workspace, jobs, access, plots, body, operation_key=operation_key,
            owner_run_id=owner_run_id, request_hash=request_hash,
        )
