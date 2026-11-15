# SPDX-License-Identifier: AGPL-3.0-only
"""Compare the untouched legacy decoder on the same bounded real-image input."""

import ast
import hashlib
import json
import re
import sqlite3
from pathlib import Path

import cv2
import numpy as np
import onnxruntime
import rasterio
from PIL import Image, ImageDraw
from rasterio.enums import Resampling
from shapely.geometry import Polygon, mapping, shape

ROOT = Path(__file__).resolve().parents[2]
target = ROOT / "artifacts/real-acceptance"
report = json.loads((target / "report.json").read_text("utf-8"))
model = Path(report["inputs"]["model"])
source = next((ROOT.parent / "CODE").rglob("plot_auto_segment_core.py"))
text = source.read_text("utf-8-sig")
# Evaluate the original class only, avoiding its CLI and all writes/pycache in CODE.
# Constructor is replaced by equivalent CPU session/config initialization below;
# preprocess, infer, NMS, mask decode and coordinate scaling are the original methods.
node = next(
    node
    for node in ast.parse(text).body
    if isinstance(node, ast.ClassDef) and node.name == "YOLOSeg"
)
namespace = {"np": np, "cv2": cv2}
exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), namespace)  # noqa: S102 - trusted, user-authorized legacy class
legacy = namespace["YOLOSeg"].__new__(namespace["YOLOSeg"])
config = (model.parent / "config.yaml").read_text("utf-8")


def number(key):
    return float(re.search(rf"^{key}:\s*([\d.]+)", config, re.MULTILINE)[1])


legacy.session = onnxruntime.InferenceSession(
    str(model), providers=["CPUExecutionProvider"]
)
legacy.input_name = legacy.session.get_inputs()[0].name
legacy.input_shape = legacy.session.get_inputs()[0].shape
legacy.input_height, legacy.input_width = legacy.input_shape[2:]
legacy.iou_thres = number("nms_threshold")
legacy.conf_thres = number("confidence_threshold")
legacy.epsilon_factor = number("epsilon_factor")
legacy.filter_classes, legacy.classes, legacy.nc, legacy.agnostic = (
    None,
    ["plot"],
    1,
    False,
)
rgb_id = next(
    item["dataset_id"] for item in report["imports"] if item["name"] == "wyl0716rbg"
)
with sqlite3.connect(
    f"file:{Path(report['workspace'], 'yzpt.db').as_posix()}?mode=ro", uri=True
) as database:
    data = json.loads(
        database.execute("SELECT data FROM entity WHERE id=?", (rgb_id,)).fetchone()[0]
    )
cog = Path(report["workspace"]) / data["path_rel"]
with rasterio.open(cog) as src:
    ratio = min(1, 960 / src.width, 960 / src.height)
    sw, sh = round(src.width * ratio), round(src.height * ratio)
    image = src.read(
        [1, 2, 3], out_shape=(3, sh, sw), resampling=Resampling.bilinear
    ).transpose(1, 2, 0)
    results = legacy.predict_shapes(cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    polygons = [
        Polygon(
            [
                src.transform * (float(x * src.width / sw), float(y * src.height / sh))
                for x, y in item["points"]
            ]
        )
        for item in results
    ]
    predictions = json.loads((target / "predictions-cpu.geojson").read_text("utf-8"))
    current = [shape(feature["geometry"]) for feature in predictions["features"]]
    ious = [
        max(a.intersection(b).area / a.union(b).area for b in polygons if b.is_valid)
        for a in current
    ]
    report["legacy_comparison"] = {
        "legacy_class_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "input": f"same imported real RGB COG sampled bilinearly to {sw}x{sh}; no synthetic pixels",
        "rgb_tensor_sha256": hashlib.sha256(image.tobytes()).hexdigest(),
        "legacy_count": len(polygons),
        "new_count": len(current),
        "nearest_iou_min": min(ious),
        "nearest_iou_median": float(np.median(ious)),
        "nearest_iou_mean": float(np.mean(ious)),
        "human_accuracy": "not measured",
        "difference": "both epsilon=0.01; native CRS mapping uses exact integer left letterbox padding, avoiding the legacy half-pixel shift on odd padding",
    }
    assert len(current) == len(polygons) and min(ious) > 0.95
    (target / "legacy-predictions.geojson").write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": mapping(polygon),
                        "properties": {"confidence": float(results[index]["score"][0])},
                    }
                    for index, polygon in enumerate(polygons)
                ],
                "crs": src.crs.to_string(),
            }
        ),
        "utf-8",
    )
    overlay = Image.fromarray(image)
    draw = ImageDraw.Draw(overlay)
    inverse = ~src.transform
    for polygon in current:
        points = [inverse * (x, y) for x, y in polygon.exterior.coords]
        draw.line(
            [(x * sw / src.width, y * sh / src.height) for x, y in points],
            fill=(255, 180, 20),
            width=2,
        )
    overlay.save(target / "real-prediction-overlay.png")
(target / "report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
)
print(json.dumps(report["legacy_comparison"], indent=2))
