from __future__ import annotations

from io import BytesIO

import numpy as np
import rasterio
from PIL import Image, ImageFilter
from rasterio.errors import WindowError
from rasterio.features import geometry_mask, geometry_window
from rasterio.warp import transform_geom

from ..core import UserError, inside
from ..plot_dependencies import geometry_version
from ..plots import Plots
from ..workflow_models import ComparisonRequest, ReviewRequest
from .phenotyping import current_source, list_measurements
from .trial_design import save_version


def prepare_comparison(workspace, request: ComparisonRequest) -> dict:
    with workspace.lock:
        layout = workspace.get("trial_layout", request.layout_id)
        if len({item.observation_id for item in request.inputs}) != len(request.inputs):
            raise UserError("请选择不同日期的观测记录", "duplicate_observation")
        links = {row["observation_id"]: row for row in layout["data"]["links"]
                 if row["trial_plot_uid"] == request.trial_plot_uid and row["state"] == "matched"}
        inputs = []
        label = ""
        for item in request.inputs:
            link = links.get(item.observation_id)
            if not link:
                raise UserError("该观测没有此试验小区的有效映射", "unmatched_trial_plot")
            observation = workspace.get("observation", item.observation_id)
            dataset = workspace.get("dataset", item.dataset_id)
            if dataset["parent_id"] != item.observation_id or dataset["data"]["kind"] != "raster":
                raise UserError("请选择各观测下的栅格影像", "invalid_input")
            collection = Plots(workspace).collection(item.observation_id)
            feature = next((value for value in collection["features"] if value["id"] == link["plot_id"]), None)
            if not feature or geometry_version(feature["geometry"], collection["crs"]) != link["geometry_version"]:
                raise UserError("小区边界已修改，请先更新布局", "revision_conflict", 409)
            source = current_source(workspace, dataset)
            if not source["file"]:
                raise UserError("该观测的影像文件不存在", "input_missing")
            label = feature["properties"]["plot_code"]
            measurements = [row for row in list_measurements(workspace, observation_id=item.observation_id)
                            if row["plot_id"] == feature["id"] and row["dataset_id"] == item.dataset_id
                            and not {"stale_geometry", "source_changed", "source_deleted"}.intersection(row["qc"])]
            inputs.append(item.model_dump() | {
                "name": observation["name"], "date": observation["data"].get("observed_at"),
                "dataset_name": dataset["name"], "plot_id": feature["id"], "geometry": feature["geometry"],
                "crs": collection["crs"], "geometry_version": link["geometry_version"],
                "source": source, "measurements": [
                    {key: row[key] for key in ("id", "trait_label", "value", "unit", "qc")}
                    for row in measurements
                ],
            })
        return save_version(workspace, "plot_comparison", layout["parent_id"], {
            "layout_id": request.layout_id, "trial_plot_uid": request.trial_plot_uid,
            "name": label, "inputs": inputs,
        })


def plot_preview(workspace, identifier: str, index: int) -> bytes:
    with workspace.lock:
        data = workspace.get("plot_comparison", identifier)["data"]
        if not 0 <= index < len(data["inputs"]):
            raise UserError("观测证据不存在", "not_found", 404)
        item = data["inputs"][index]
        dataset = workspace.get("dataset", item["dataset_id"])
        if current_source(workspace, dataset) != item["source"]:
            raise UserError("原影像已改变，无法读取这版证据", "source_changed", 409)
        path = inside(workspace.require(), dataset["data"]["path_rel"])
        with rasterio.open(path) as source:
            if not source.crs:
                raise UserError("影像缺少坐标系", "missing_georeference")
            geometry = transform_geom(item["crs"], source.crs, item["geometry"])
            try:
                geometry_window(source, [geometry])
                window = geometry_window(source, [geometry], pad_x=8, pad_y=8)
            except WindowError as error:
                raise UserError("影像没有覆盖该小区", "outside_raster") from error
            scale = min(1.0, 480 / max(window.height, window.width))
            height, width = max(1, round(window.height * scale)), max(1, round(window.width * scale))
            roles = {band.get("role"): band["index"] for band in dataset["data"]["meta"].get("bands", [])}
            bands = [roles[key] for key in ("red", "green", "blue")] if (
                {"red", "green", "blue"} <= roles.keys()) else [1, 1, 1]
            raw = source.read(bands, window=window, out_shape=(3, height, width), masked=True)
            valid = ~np.ma.getmaskarray(raw).any(axis=0) & np.isfinite(raw.data).all(axis=0)
            pixels = np.zeros((height, width, 3), dtype="uint8")
            for channel in range(3):
                values = raw.data[channel]
                if valid.any():
                    low, high = (0, 255) if values.dtype == np.uint8 else np.percentile(values[valid], [2, 98])
                    pixels[..., channel][valid] = np.clip(
                        (values[valid].astype(float) - low) / max(high - low, 1e-9) * 255, 0, 255,
                    ).astype("uint8")
            affine = source.window_transform(window) * rasterio.Affine.scale(window.width / width,
                                                                               window.height / height)
            mask = geometry_mask([geometry], (height, width), affine, invert=True)
            outline = mask & ~np.asarray(Image.fromarray(mask.astype("uint8")).filter(ImageFilter.MinFilter(3)),
                                         dtype=bool)
            pixels[outline] = (255, 200, 42)
        buffer = BytesIO()
        Image.fromarray(pixels).save(buffer, format="PNG")
        return buffer.getvalue()


def review_comparison(workspace, identifier: str, review: ReviewRequest, actor: str) -> dict:
    with workspace.lock:
        comparison = workspace.get("plot_comparison", identifier)
        reason = review.reason.strip()
        if not reason:
            raise UserError("须填写边界核验理由", "review_reason_required")
        if review.decision == "included":
            for index in range(len(comparison["data"]["inputs"])):
                plot_preview(workspace, identifier, index)
        return save_version(workspace, "boundary_review", comparison["parent_id"],
                            {"comparison_id": identifier, "decision": review.decision,
                             "reason": reason, "actor": actor, "inputs": [
                                 {"plot_id": item["plot_id"], "geometry_version": item["geometry_version"]}
                                 for item in comparison["data"]["inputs"]
                             ]})
