"""Single-image leaf phenotyping and agent-authored analyses in the shared study store."""

from __future__ import annotations

import ast
import csv
import json
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core import UserError, inside, now
from . import dataset, image_study, runtime


class LeafImageSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_dir: str = Field(min_length=1)
    metadata_file: str = Field(min_length=1)
    image_column: str = "file_name"
    images: list[str] = Field(default_factory=list)


class LeafStudyRequest(LeafImageSource):
    name: str = Field(min_length=1, max_length=120)
    checkpoint: str = Field(min_length=1)
    model_type: Literal["vit_h", "vit_l", "vit_b"] = "vit_h"
    device: Literal["auto", "cpu", "cuda:0"] = "auto"
    resize_factor: float = Field(default=0.5, gt=0, le=1)
    points_per_side: int = Field(default=32, ge=1, le=128)
    points_per_batch: int = Field(default=16, ge=1, le=64)
    pred_iou_threshold: float = Field(default=0.88, gt=0, lt=1)
    stability_threshold: float = Field(default=0.95, gt=0, lt=1)
    crop_layers: int = Field(default=1, ge=0, le=2)
    min_mask_region_area: int = Field(default=200, ge=0)
    color_mode: Literal["rgb", "reference_bgr"] = "rgb"
    mask_merge: Literal["union", "xor"] = "union"
    method_source: str = Field(min_length=1)


class ResearchScriptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    input_file: str = Field(min_length=1)
    script: str = Field(min_length=1)
    timeout_seconds: float = Field(default=300, gt=0, le=3600)


def read_images(body: LeafImageSource) -> tuple[Path, list[dict]]:
    source = Path(body.source_dir).resolve()
    if not Path(body.source_dir).is_absolute() or not source.is_dir():
        raise UserError("图像目录不存在或不是绝对路径", "leaf_source")
    metadata = inside(source, body.metadata_file)
    if not metadata.is_file() or metadata.suffix.lower() != ".csv":
        raise UserError("请选择目录内的 CSV 元数据", "leaf_metadata")
    with metadata.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or body.image_column not in rows[0]:
        raise UserError("元数据为空或缺少图像列", "leaf_metadata")
    selected = []
    seen = set()
    for row in rows:
        name = row[body.image_column]
        if not name or None in row or any(v is None for v in row.values()):
            raise UserError("元数据存在缺失列或图像路径", "leaf_metadata")
        path = inside(source, name)
        if not path.is_file() or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
            raise UserError(f"图像不存在或格式不支持：{name}", "leaf_image")
        if str(path) in seen:
            raise UserError("元数据重复引用同一图像", "leaf_duplicate")
        seen.add(str(path))
        if not body.images or name in body.images:
            selected.append({"file_name": name, "path": str(path), "metadata": row})
    if not selected or (body.images and set(body.images) != {r["file_name"] for r in selected}):
        raise UserError("筛选图像不存在于元数据", "leaf_selection")
    return metadata, selected


def inspect_images(body: LeafImageSource) -> dict:
    metadata, rows = read_images(body)
    return {"image_count": len(rows), "columns": list(rows[0]["metadata"]),
            "metadata_sha256": dataset.file_digest(metadata),
            "sample": [row["metadata"] for row in rows[:5]],
            "unit": "image", "area_unit": "pixel²",
            "biological_independence": "Must be established from the source study; images are not automatically independent plants."}


def submit_extraction(ws, jobs, body: LeafStudyRequest, *, operation_key=None, owner_run_id=None):
    from .service import _devices, root

    root(ws)
    metadata, _ = read_images(body)
    checkpoint = Path(body.checkpoint)
    if not checkpoint.is_absolute() or not checkpoint.is_file():
        raise UserError("SAM 权重不存在或不是绝对路径", "leaf_checkpoint")
    if runtime.require_installed().outdated:
        raise UserError("请先更新视觉运行时依赖", "cv_runtime_update_required", 409)
    device, runner = _devices(body.device)
    return jobs.submit("cv", f"叶片表型 · {body.name}", {
        "op": "image_study_leaf", "request": body.model_dump(),
        "metadata_sha256": dataset.file_digest(metadata), "checkpoint_sha256": dataset.file_digest(checkpoint),
        "device": device, "runner_device": runner,
    }, operation_key=operation_key, owner_run_id=owner_run_id)


def submit_script(ws, jobs, study_id: str, body: ResearchScriptRequest, *, operation_key=None, owner_run_id=None):
    view = image_study.read_study(ws, study_id)
    if body.input_file not in view.files or Path(body.input_file).suffix.lower() != ".csv":
        raise UserError("请选择该研究登记的 CSV 文件", "research_input")
    try:
        ast.parse(body.script)
    except SyntaxError as error:
        raise UserError(f"研究脚本语法错误：第 {error.lineno} 行，{error.msg}", "research_syntax") from error
    return jobs.submit("cv", f"研究计算 · {body.name}", {
        "op": "image_study_script", "request": body.model_dump(),
        "source": view.model_dump(include={"id", "image_count", "subject_count"}),
        "input_sha256": dataset.file_digest(inside(ws.require(), body.input_file)), "device": "cpu",
    }, operation_key=operation_key, owner_run_id=owner_run_id)


def run(root: Path, params: dict, progress, cancel) -> dict:
    folder = root / "results" / "image-studies" / params["_job_id"]
    folder.mkdir(parents=True, exist_ok=True)
    if params["op"] == "image_study_script":
        return _run_script(root, folder, params, progress, cancel)
    body = LeafStudyRequest.model_validate(params["request"])
    metadata, rows = read_images(body)
    if dataset.file_digest(metadata) != params["metadata_sha256"]:
        raise UserError("排队期间元数据已改变", "leaf_source_changed", 409)
    if dataset.file_digest(Path(body.checkpoint)) != params["checkpoint_sha256"]:
        raise UserError("排队期间模型权重已改变", "leaf_model_changed", 409)
    shutil.copyfile(metadata, folder / "metadata.csv")
    for row in rows:
        if cancel.is_set():
            raise UserError("已取消", "cancelled")
        row["sha256"] = dataset.file_digest(Path(row["path"]))
    recipe = {"version": 1, "family": "leaf_only_sam", "request": body.model_dump(),
              "checkpoint_sha256": params["checkpoint_sha256"], "metadata_sha256": params["metadata_sha256"],
              "implementation_sha256": dataset.file_digest(Path(__file__).with_name("leaf_study_runner.py")),
              "units": {"projected_leaf_area": "pixel²"}, "scale_calibrated": False}
    dataset.write_document(folder / "recipe.json", recipe)
    dataset.write_document(folder / "manifest.json", rows)
    result = runtime.run_operation("leaf_study_extract", {
        "rows": rows, "recipe": recipe, "output": str(folder), "device": params["runner_device"],
    }, folder / "logs", cancel=cancel,
        on_message=lambda m: progress(float(m.get("value", 0)), m.get("message", ""))
        if m.get("type") == "progress" else None)
    return image_study._finish(root, folder, {
        "name": body.name, "kind": "leaf_extraction", "created_at": now(),
        "image_count": len(rows), "subject_count": 0, "recipe": recipe,
        "summary": result | {"csv_sha256": dataset.file_digest(folder / "phenotypes.csv"),
                              "unit": "image", "area_unit": "pixel²"},
    })


def _run_script(root: Path, folder: Path, params: dict, progress, cancel) -> dict:
    from ..agent.native import NativeExecutionRequest, NativeExecutor

    body = ResearchScriptRequest.model_validate(params["request"])
    source = inside(root, body.input_file)
    if dataset.file_digest(source) != params["input_sha256"]:
        raise UserError("原研究输入已改变", "research_input_changed", 409)
    input_path = folder / "input.csv"
    shutil.copyfile(source, input_path)
    (folder / "analysis.py").write_text(body.script, encoding="utf-8")
    recipe = {"version": 1, "family": "python_analysis", "source_study_id": params["source"]["id"],
              "input_file": body.input_file, "input_sha256": params["input_sha256"],
              "script_sha256": dataset.file_digest(folder / "analysis.py")}
    dataset.write_document(folder / "recipe.json", recipe)
    progress(0.05, "执行研究脚本")
    execution = NativeExecutor(root).execute(NativeExecutionRequest(
        run_id=params["_job_id"], job_id=params["_job_id"], language="python", script=body.script,
        argv=[str(input_path), str(folder)], cwd=str(folder), timeout_seconds=body.timeout_seconds,
        environment={"MPLBACKEND": "Agg"}), cancel)
    dataset.write_document(folder / "execution.json", execution.model_dump())
    if execution.state != "succeeded":
        detail = execution.stderr.preview[-2000:] if execution.stderr else execution.error or execution.state
        raise UserError(f"研究脚本未完成（{execution.state}）：{detail}", "research_execution_failed")
    if dataset.file_digest(input_path) != params["input_sha256"] or dataset.file_digest(source) != params["input_sha256"]:
        raise UserError("研究脚本改变了输入数据，结果未发布", "research_input_changed", 409)
    report_path = folder / "analysis.json"
    if not report_path.is_file():
        raise UserError("脚本未生成 analysis.json", "research_report_missing")
    try:
        summary = json.loads(report_path.read_text("utf-8-sig"))
        if not isinstance(summary, dict):
            raise ValueError("object required")
        json.dumps(summary, allow_nan=False)
        tables = summary.get("tables", [])
        if not isinstance(tables, list) or any(not isinstance(t, dict) or not isinstance(t.get("title"), str)
                or not isinstance(t.get("rows"), list) or any(not isinstance(r, dict) for r in t["rows"])
                for t in tables):
            raise ValueError("tables require title and object rows")
        # Do not publish symlinks created by an arbitrary native script.
        for path in folder.rglob("*"):
            if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError("linked output")
    except (ValueError, TypeError) as error:
        raise UserError("analysis.json 格式无效、含非有限数值或输出链接", "research_report_invalid") from error
    progress(1, "研究计算完成")
    return image_study._finish(root, folder, {
        "name": body.name, "kind": "script_analysis", "created_at": now(),
        "source_study_id": params["source"]["id"], "image_count": params["source"]["image_count"],
        "subject_count": params["source"]["subject_count"], "recipe": recipe, "summary": summary,
    })
