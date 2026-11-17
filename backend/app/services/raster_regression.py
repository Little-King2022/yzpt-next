from __future__ import annotations

import ast

import rasterio

from ..core import UserError, inside, now
from ..db import Entity
from ..phenotyping import signature
from ..raster_regression.samples import digest, freeze_samples
from ..raster_regression.schemas import RasterRegressionRequest, RasterRegressionView


def factor_definition(dataset: dict, band: dict | None = None) -> tuple[bool, str]:
    meta = dataset["data"].get("meta", {})
    provenance = meta.get("provenance", {})
    derived = dataset["data"].get("role") == "derived" or meta.get("data_role") in {"phenotype_index", "regression_prediction"}
    parameters = provenance.get("params", {})
    if not isinstance(parameters, dict):
        parameters = {}
    parameters = {key: value for key, value in parameters.items() if key not in {
        "observation_id", "dataset_id", "plot_ids", "name", "source_path", "source_dataset_id"}}
    expression = parameters.get("expression")
    if expression:
        try:
            parameters["expression"] = ast.dump(ast.parse(expression.strip(), mode="eval"), include_attributes=False)
        except (SyntaxError, ValueError):
            pass
    known = bool(provenance.get("algorithm_version") and parameters) or bool(provenance.get("model_sha256")) or bool(provenance.get("tool") and parameters)
    definition = {"version": provenance.get("algorithm_version"), "tool": provenance.get("tool"),
                  "parameters": parameters, "model_sha256": provenance.get("model_sha256")}
    if (band or {}).get("role") == "band_math" or (band is None and expression):
        # Positional bN formulas cannot prove the same physical upstream bands across sources.
        definition["positional_formula_source"] = provenance.get("source_dataset_id") or dataset.get("id")
        definition["positional_formula_input_sha256"] = provenance.get("input_sha256")
    return derived, digest(definition) if known else ""


def prepare_regression(workspace, plots, body: RasterRegressionRequest) -> dict:
    with workspace.lock:
        observation = workspace.get("observation", body.observation_id)
        factors = []
        for index, factor in enumerate(body.factors):
            dataset = workspace.get("dataset", factor.dataset_id)
            if dataset["parent_id"] != body.observation_id or dataset["data"].get("kind") != "raster":
                raise UserError("因子须为目标观测中的栅格影像", "invalid_regression_factor")
            path = inside(workspace.require(), dataset["data"]["path_rel"])
            with rasterio.open(path) as source:
                if not source.crs or factor.band > source.count:
                    raise UserError("因子缺少坐标系或波段超出范围", "invalid_regression_factor")
                band = next((value for value in dataset["data"].get("meta", {}).get("bands", [])
                             if value.get("index") == factor.band), {})
                derived, definition = factor_definition(dataset, band)
                factors.append({"dataset_id": dataset["id"], "revision": dataset["updated_at"],
                    "name": factor.name or f"factor_{index + 1}", "band": factor.band,
                    "path_rel": dataset["data"]["path_rel"], "file_signature": signature(path),
                    "semantics": {"dataset_id": dataset["id"], "band": factor.band,
                        "data_role": dataset["data"].get("meta", {}).get("data_role", ""),
                        "band_role": band.get("role", ""), "unit": band.get("unit", ""),
                        "scale": source.scales[factor.band - 1],
                        "offset": source.offsets[factor.band - 1]},
                    "crs": source.crs.to_string()})
                factors[-1]["source_provenance"] = dataset["data"].get("meta", {}).get("provenance", {})
                factors[-1]["semantics"] |= {"derived": derived, "definition_sha256": definition}
        if len({factor["name"] for factor in factors}) != len(factors):
            raise UserError("因子名称不能重复", "duplicate_factor_names")
        grid = workspace.get("dataset", body.prediction_grid_dataset_id or body.factors[0].dataset_id)
        if grid["parent_id"] != body.observation_id or grid["data"].get("kind") != "raster":
            raise UserError("预测网格须为目标观测中的栅格", "invalid_prediction_grid")
        grid_path = inside(workspace.require(), grid["data"]["path_rel"])
        with rasterio.open(grid_path) as source:
            if not source.crs:
                raise UserError("预测网格缺少坐标系", "invalid_prediction_grid")
        samples = freeze_samples(workspace, plots, body) if body.samples else None
        model = None
        if body.reuse_model_id:
            previous = RasterRegressionView.model_validate(workspace.get("raster_regression", body.reuse_model_id)["data"])
            model = previous.model.model_dump() | {"source_model_id": previous.id}
            if model["grouping"] is None:
                model |= {"grouping": previous.request.grouping,
                    "grouping_crs": previous.input_snapshot.get("grouping_crs", ""),
                    "spatial_block_size_m": previous.request.spatial_block_size_m}
            if body.samples and (body.grouping != model["grouping"] or (body.grouping == "spatial" and body.spatial_block_size_m != model["spatial_block_size_m"])):
                raise UserError("外部验证须沿用训练模型的分组策略和空间网格", "model_grouping_mismatch")
            if model["version"] != "1.0.0" or len(factors) != len(model["feature_names"]) or len(factors) != len(model["factor_semantics"]):
                raise UserError("因子数量与已保存模型不一致", "model_factor_mismatch")
            for factor, name, expected in zip(factors, model["feature_names"], model["factor_semantics"], strict=True):
                actual = factor["semantics"]
                identity = actual["dataset_id"] == expected["dataset_id"] and actual["band"] == expected["band"]
                confirmed = bool(expected.get("band_role") and expected.get("unit")) and (
                    not expected.get("derived") or bool(expected.get("definition_sha256")))
                keys = ["data_role", "band_role", "unit", "scale", "offset"]
                if "derived" in expected:
                    keys.extend(["derived", "definition_sha256"])
                elif not identity and actual.get("derived"):
                    confirmed = False
                if factor["name"] != name or (not identity and not confirmed) or any(actual.get(key) != expected.get(key) for key in keys):
                    raise UserError("因子语义、单位或顺序与模型不一致", "model_factor_mismatch")
            if body.response_unit and body.response_unit != model["response_unit"]:
                raise UserError("响应单位与模型不一致", "response_unit_mismatch")
        frozen = {"observation": {"id": observation["id"], "revision": observation["updated_at"],
                    "name": observation["name"]}, "factors": factors,
                  "grid": {"dataset_id": grid["id"], "revision": grid["updated_at"],
                    "path_rel": grid["data"]["path_rel"], "file_signature": signature(grid_path)},
                  "samples": samples, "reuse_model": model}
        return {"request": body.model_dump(), "_snapshot": frozen,
                "snapshot_sha256": digest(frozen), "observation_id": body.observation_id}


def submit_regression(workspace, jobs, plots, body: RasterRegressionRequest, *,
                      operation_key: str | None = None, owner_run_id: str | None = None,
                      request_hash: str | None = None) -> dict:
    with workspace.lock:
        params = prepare_regression(workspace, plots, body)
        if request_hash:
            params["_agent_request_hash"] = request_hash
        return jobs.submit("raster_regression", body.title or "栅格回归", params,
                           operation_key=operation_key, owner_run_id=owner_run_id)


def list_regressions(workspace) -> list[RasterRegressionView]:
    return [RasterRegressionView.model_validate(row["data"]) for row in workspace.list("raster_regression")]


def publish_regression(workspace, session, job_id: str, job_data: dict, payload: dict) -> None:
    view = RasterRegressionView.model_validate(payload["raster_regression"])
    existing = session.get(Entity, view.id)
    if existing:
        if existing.kind != "raster_regression" or existing.data.get("job_id") != job_id:
            raise UserError("回归结果编号冲突", "regression_conflict", 409)
    else:
        session.add(Entity(id=view.id, kind="raster_regression", parent_id=view.observation_id,
            name=view.title, data=view.model_dump(), created_at=now(), updated_at=now()))
    payload["regression_id"] = view.id
    workspace.audit(session, "raster_regression.output", view.id, {"job_id": job_id,
        "validation_n": view.validation_metrics.n if view.validation_metrics else 0})
