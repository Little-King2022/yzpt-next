# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic ONNX protocol tests, not agricultural accuracy/golden tests."""

import hashlib

import numpy as np
import onnx
import pytest
import rasterio
from onnx import TensorProto, helper, numpy_helper
from rasterio.transform import from_origin
from shapely.geometry import shape

from app.autolabel import run
from app.core import UserError


@pytest.fixture
def protocol_input(tmp_path):
    image = tmp_path / "影像 输入.tif"
    with rasterio.open(
        image,
        "w",
        driver="GTiff",
        width=256,
        height=256,
        count=3,
        dtype="uint8",
        crs="EPSG:32650",
        transform=from_origin(500000, 3300000, 0.05, 0.05),
    ) as dst:
        dst.write(np.full((3, 256, 256), 100, dtype=np.uint8))
    detection = np.zeros((1, 37, 1), dtype=np.float32)
    detection[0, :6, 0] = [128, 128, 128, 128, 0.9, 1]
    proto = np.ones((1, 32, 64, 64), dtype=np.float32)
    graph = helper.make_graph(
        [
            helper.make_node(
                "Constant", [], ["detections"], value=numpy_helper.from_array(detection)
            ),
            helper.make_node("Constant", [], ["masks"], value=numpy_helper.from_array(proto)),
        ],
        "test-only-decoder-contract",
        [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, 256, 256])],
        [
            helper.make_tensor_value_info("detections", TensorProto.FLOAT, [1, 37, 1]),
            helper.make_tensor_value_info("masks", TensorProto.FLOAT, [1, 32, 64, 64]),
        ],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=10)
    path = tmp_path / "测试 模型.onnx"
    onnx.save(model, path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    params = {
        "model_path": str(path),
        "model_sha256": digest,
        "model_source": "test-only generated ONNX contract",
        "model_license": "AGPL-3.0-only",
        "device": "cpu",
        "path_rel": image.name,
        "confidence": 0.35,
        "iou": 0.45,
        "tile_size": 256,
    }
    return tmp_path, params


def test_onnx_segmentation_decoder(protocol_input):
    root, params = protocol_input
    progress = []
    result = run(root, params, lambda fraction, message: progress.append(fraction))
    assert result["device"] == "cpu"
    assert result["pending"]["crs"] == "EPSG:32650"
    assert len(result["pending"]["features"]) == 1
    polygon = shape(result["pending"]["features"][0]["geometry"])
    # Prototype crop [16,48) is bilinearly upsampled 4x; sigmoid(1) > .5
    # produces contour pixels [65,190], rather than cropping the final mask.
    assert polygon.area == pytest.approx((125 * 0.05) ** 2, rel=1e-6)
    assert result["model"]["sha256"] == params["model_sha256"]
    assert progress[-1] == 1


def test_model_hash_mismatch(protocol_input):
    root, params = protocol_input
    with pytest.raises(UserError, match="校验值"):
        run(root, params | {"model_sha256": "0" * 64}, lambda *_: None)


def test_empty_detection_is_not_fake_success(protocol_input):
    root, params = protocol_input
    with pytest.raises(UserError, match="未识别到有效小区"):
        run(root, params | {"confidence": 0.95}, lambda *_: None)


def test_cuda_or_explicit_cpu_fallback(protocol_input):
    root, params = protocol_input
    messages = []
    result = run(
        root, params | {"device": "cuda:0"}, lambda _fraction, message: messages.append(message)
    )
    assert result["device"] in ("cpu", "cuda:0")
    if result["device"] == "cpu":
        assert any("回退 CPU" in message for message in messages)


def test_geographic_overlap_deduplication(protocol_input):
    root, params = protocol_input
    with rasterio.open(
        root / params["path_rel"],
        "w",
        driver="GTiff",
        width=1280,
        height=1024,
        count=3,
        dtype="uint8",
        crs="EPSG:4326",
        transform=from_origin(120, 32, 1e-8, 1e-8),
    ) as dst:
        dst.write(np.full((3, 1024, 1280), 100, dtype=np.uint8))
    result = run(root, params | {"mode": "tiled", "tile_size": 1024, "iou": 0.25}, lambda *_: None)
    assert len(result["pending"]["features"]) == 1
