"""Non-geospatial image-series phenotyping shared by Classic and the CV Agent."""

from __future__ import annotations

import json
import math
import shutil
import zipfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core import UserError, inside, now, uid
from . import dataset, runtime

TRAITS = ("leaf_count", "projected_leaf_area", "average_leaf_area", "diameter", "perimeter",
          "compactness", "stockiness")


class ImageSeriesSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_dir: str = Field(min_length=1)
    metadata_file: str = Field(min_length=1)
    image_column: str = "file_name"
    subject_column: str = "plant_id"
    group_column: str = "ecotype"
    time_column: str = "days_after_sowing"
    subjects: list[str] = Field(default_factory=list, max_length=10000)
    time_min: float | None = Field(default=None, allow_inf_nan=False)
    time_max: float | None = Field(default=None, allow_inf_nan=False)


class ImageStudyRequest(ImageSeriesSource):
    name: str = Field(min_length=1, max_length=120)
    model_dir: str = Field(min_length=1)
    pixel_size_cm: float = Field(gt=0, allow_inf_nan=False)
    scale_source: str = Field(min_length=1, max_length=1000)
    threshold: float = Field(default=0.8, gt=0, lt=1)
    mask_threshold: float = Field(default=0.5, gt=0, lt=1)
    overlap_threshold: float = Field(default=0.8, gt=0, le=1)
    morphology: Literal["union_arc", "xor_boundary_pixels"] = "union_arc"
    device: Literal["auto", "cpu", "cuda:0"] = "auto"


class ImageStudyAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trait: Literal["leaf_count", "projected_leaf_area", "average_leaf_area", "diameter", "perimeter",
                   "compactness", "stockiness"] = "projected_leaf_area"
    time_bin: Literal["observation", "day"] = "observation"
    missing: Literal["error", "complete_subjects"] = "error"


class ImageStudyView(BaseModel):
    id: str
    name: str
    kind: Literal["extraction", "analysis", "leaf_extraction", "script_analysis"]
    created_at: str
    source_study_id: str | None = None
    image_count: int = 0
    subject_count: int = 0
    summary: dict = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list)
    recipe: dict = Field(default_factory=dict)


def _source(body: ImageSeriesSource) -> tuple[Path, Path]:
    source = Path(body.source_dir).resolve()
    if not Path(body.source_dir).is_absolute() or not source.is_dir():
        raise UserError("图像目录不存在或不是绝对路径", "image_series_source")
    metadata = inside(source, body.metadata_file)
    if not metadata.is_file() or metadata.suffix.lower() not in {".json", ".csv"}:
        raise UserError("请选择目录内的 CSV 或 JSON 元数据", "image_series_metadata")
    return source, metadata


def read_series(body: ImageSeriesSource) -> list[dict]:
    import pandas as pd

    source, metadata = _source(body)
    try:
        frame = pd.read_csv(metadata, dtype={body.subject_column: str, body.group_column: str}) \
            if metadata.suffix.lower() == ".csv" else pd.DataFrame(json.loads(metadata.read_text("utf-8-sig")))
        columns = [body.image_column, body.subject_column, body.group_column, body.time_column]
        frame = frame[columns].copy()
        frame.columns = ["file_name", "subject", "group", "time"]
        if frame.isna().any().any():
            raise ValueError("missing values")
        frame["time"] = pd.to_numeric(frame["time"], errors="raise")
        if not all(math.isfinite(v) for v in frame["time"]):
            raise ValueError("nonfinite time")
        for key in ("file_name", "subject", "group"):
            frame[key] = frame[key].astype(str)
            if (frame[key].str.strip() == "").any():
                raise ValueError("empty identity")
        if frame.duplicated(["subject", "time"]).any() or frame["file_name"].duplicated().any():
            raise UserError("图像或植株时间点重复", "image_series_duplicate")
        if frame.groupby("subject")["group"].nunique().max() != 1:
            raise UserError("同一植株不能属于多个组", "image_series_group")
        if body.subjects:
            if set(body.subjects) - set(frame.subject):
                raise UserError("筛选包含不存在的植株", "image_series_subject")
            frame = frame[frame.subject.isin(body.subjects)]
        if body.time_min is not None:
            frame = frame[frame.time >= body.time_min]
        if body.time_max is not None:
            frame = frame[frame.time <= body.time_max]
        if frame.empty:
            raise UserError("筛选后没有图像", "image_series_empty")
        rows = frame.sort_values(["subject", "time"]).to_dict("records")
        for row in rows:
            path = inside(source, row["file_name"])
            if not path.is_file():
                raise UserError(f"图像不存在：{row['file_name']}", "image_series_missing")
            row["path"] = str(path)
        return rows
    except (ValueError, KeyError, TypeError) as error:
        raise UserError("元数据列缺失、长度不一致或数值无效", "image_series_metadata") from error


def inspect_series(body: ImageSeriesSource) -> dict:
    rows = read_series(body)
    groups = sorted({r["group"] for r in rows})
    times = sorted({r["time"] for r in rows})
    counts = {g: len({r["subject"] for r in rows if r["group"] == g}) for g in groups}
    return {"image_count": len(rows), "subject_count": sum(counts.values()), "groups": counts,
            "time_count": len(times), "time_range": [times[0], times[-1]],
            "balanced": len(rows) == sum(counts.values()) * len(times),
            "samples": [{k: r[k] for k in ("file_name", "subject", "group", "time")} for r in rows[:5]]}


def _model(path: str) -> dict:
    folder = Path(path)
    if not folder.is_absolute():
        raise UserError("模型目录必须是绝对路径", "image_series_model")
    names = ("config.json", "preprocessor_config.json", "model.safetensors")
    if any(not (folder / name).is_file() for name in names):
        raise UserError("模型缺少配置、预处理配置或 safetensors 权重", "image_series_model")
    config = json.loads((folder / "config.json").read_text("utf-8"))
    if config.get("model_type") != "mask2former":
        raise UserError("图像时序当前支持 Mask2Former 实例分割模型", "image_series_model")
    return {name: dataset.file_digest(folder / name) for name in names}


def list_studies(ws) -> list[ImageStudyView]:
    from .service import root

    root(ws)
    return [ImageStudyView.model_validate(r["data"]) for r in ws.list("cv_image_study")]


def read_study(ws, study_id: str) -> ImageStudyView:
    return ImageStudyView.model_validate(ws.get("cv_image_study", study_id)["data"])


def submit_extraction(ws, jobs, body: ImageStudyRequest, *, operation_key=None, owner_run_id=None,
                      expected_model: dict | None = None, source_study_id: str | None = None,
                      source_csv_sha256: str | None = None, source_csv_path: str | None = None) -> dict:
    from .service import _devices, root

    root(ws)
    inspect_series(body)
    if runtime.require_installed().outdated:
        raise UserError("图像时序需要更新训练运行时依赖", "cv_runtime_update_required", 409)
    hashes = _model(body.model_dir)
    if expected_model is not None and hashes != expected_model:
        raise UserError("流程模型文件已改变，不能按原流程复现", "image_series_model_changed", 409)
    device, runner = _devices(body.device)
    return jobs.submit("cv", f"图像时序 · {body.name}", {
        "op": "image_study_extract", "request": body.model_dump(), "model_hashes": hashes,
        "device": device, "runner_device": runner, "source_study_id": source_study_id,
        "source_csv_sha256": source_csv_sha256,
        "source_csv_path": source_csv_path,
    }, operation_key=operation_key, owner_run_id=owner_run_id)


def submit_analysis(ws, jobs, study_id: str, body: ImageStudyAnalysis, *, operation_key=None,
                    owner_run_id=None) -> dict:
    view = read_study(ws, study_id)
    if view.kind != "extraction":
        raise UserError("请选择表型提取结果", "image_series_extraction_required")
    return jobs.submit("cv", f"时序统计 · {view.name}", {
        "op": "image_study_analyze", "source_study_id": study_id, "name": view.name,
        "request": body.model_dump(), "device": "cpu", "source": view.model_dump(),
    }, operation_key=operation_key, owner_run_id=owner_run_id)


def reproduce(ws, jobs, study_id: str, body: ImageSeriesSource, *, operation_key=None, owner_run_id=None) -> dict:
    view = read_study(ws, study_id)
    if view.kind != "extraction":
        raise UserError("请选择包含提取流程的结果", "image_series_extraction_required")
    recipe = view.recipe
    if dataset.file_digest(Path(__file__).with_name("image_study_runner.py")) != recipe["implementation_sha256"]:
        raise UserError("提取实现已改变，请明确建立新版流程", "image_series_implementation_changed", 409)
    request = ImageStudyRequest.model_validate(recipe["request"] | body.model_dump())
    return submit_extraction(ws, jobs, request, operation_key=operation_key, owner_run_id=owner_run_id,
                             expected_model=recipe["model_hashes"], source_study_id=study_id,
                             source_csv_sha256=view.summary["csv_sha256"],
                             source_csv_path=next(p for p in view.files if p.endswith("/phenotypes.csv")))


def _finish(root: Path, folder: Path, view: dict) -> dict:
    # Job and study share the entity table: their primary keys must be distinct.
    view["id"] = uid()
    masks = folder / "masks"
    if masks.is_dir():
        with zipfile.ZipFile(folder / "instance_masks.zip", "w", compression=zipfile.ZIP_STORED) as archive:
            for path in sorted(masks.glob("*.npz")):
                archive.write(path, path.relative_to(folder).as_posix())
    files = [p.relative_to(root).as_posix() for p in folder.rglob("*") if p.is_file()
             and not {"logs", "masks"}.intersection(p.relative_to(folder).parts)]
    view["files"] = sorted(set(files) | {(folder / "study.json").relative_to(root).as_posix()})
    dataset.write_document(folder / "study.json", view)
    return {"op": "image_study", "study_id": view["id"], "study": view, "files": view["files"]}


def run(root: Path, params: dict, progress, cancel) -> dict:
    folder = root / "results" / "image-studies" / params["_job_id"]
    folder.mkdir(parents=True, exist_ok=True)
    if params["op"] == "image_study_analyze":
        from .image_study_stats import analyze

        return _finish(root, folder, analyze(root, folder, params, progress, cancel))
    body = ImageStudyRequest.model_validate(params["request"])
    rows = read_series(body)
    _, metadata = _source(body)
    shutil.copyfile(metadata, folder / ("metadata" + metadata.suffix.lower()))
    if _model(body.model_dir) != params["model_hashes"]:
        raise UserError("排队期间模型文件已改变", "image_series_model_changed", 409)
    for index, row in enumerate(rows):
        if cancel.is_set():
            raise UserError("已取消", "cancelled")
        row["sha256"] = dataset.file_digest(Path(row["path"]))
        progress(0.02 * (index + 1) / len(rows), "冻结图像清单")
    recipe = {"version": 1, "request": body.model_dump(), "model_hashes": params["model_hashes"],
              "implementation_sha256": dataset.file_digest(Path(__file__).with_name("image_study_runner.py")),
              "preprocessing": {"resize": True, "normalize": True, "rescale": True},
              "units": {"length": "cm", "area": "cm²", "time": body.time_column}}
    dataset.write_document(folder / "recipe.json", recipe)
    manifest_sha = dataset.write_document(folder / "manifest.json", rows)
    result = runtime.run_operation("image_study_extract", {
        "rows": rows, "recipe": recipe, "output": str(folder), "device": params["runner_device"],
    }, folder / "logs", cancel=cancel,
        on_message=lambda m: progress(0.02 + 0.96 * float(m.get("value", 0)), m.get("message", ""))
        if m.get("type") == "progress" else None)
    if params.get("source_study_id"):
        import pandas as pd

        previous = inside(root, params["source_csv_path"])
        if params.get("source_csv_sha256") and dataset.file_digest(previous) != params["source_csv_sha256"]:
            raise UserError("原提取结果已改变，无法核对复现差异", "image_series_csv_changed", 409)
        old = pd.read_csv(previous, dtype={"subject": str, "group": str})
        new = pd.read_csv(folder / "phenotypes.csv", dtype={"subject": str, "group": str})
        shared = new.merge(old, on=["subject", "time", "sha256"], suffixes=("_new", "_old"), validate="one_to_one")
        differences = {}
        for trait in TRAITS:
            delta = (shared[trait + "_new"] - shared[trait + "_old"]).abs()
            differences[trait] = None if delta.dropna().empty else float(delta.max())
        comparison = {"matched_subject_time_images": len(shared), "new_image_count": len(new),
                      "shared_image_hash_count": int(new.sha256.isin(old.sha256).sum()),
                      "previously_unprocessed_image_count": int((~new.sha256.isin(old.sha256)).sum()),
                      "maximum_absolute_difference": differences,
                      "scope": "Reproduction on shared images is not independent biological validation."}
        dataset.write_document(folder / "reproduction.json", comparison)
        result["reproduction"] = comparison
    csv_sha = dataset.file_digest(folder / "phenotypes.csv")
    return _finish(root, folder, {
        "id": params["_job_id"], "name": body.name, "kind": "extraction", "created_at": now(),
        "source_study_id": params.get("source_study_id"), "image_count": len(rows),
        "subject_count": len({r["subject"] for r in rows}), "recipe": recipe,
        "summary": result | {"manifest_sha256": manifest_sha, "csv_sha256": csv_sha},
    })
