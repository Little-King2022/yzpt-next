"""Add-in model library: discovery, install, provenance and auto-label by model id."""

import json
from pathlib import Path

import numpy as np
import onnx
import pytest
from conftest import wait_job
from onnx import TensorProto, helper, numpy_helper
from test_jobs_gis import raster  # noqa: F401 (fixture)

from app import model_library
from app.core import UserError


def segmentation_onnx(path, task="segment"):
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
        "test-only-segmentation-contract",
        [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, 256, 256])],
        [
            helper.make_tensor_value_info("detections", TensorProto.FLOAT, [1, 37, 1]),
            helper.make_tensor_value_info("masks", TensorProto.FLOAT, [1, 32, 64, 64]),
        ],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=10)
    for key, value in {"task": task, "names": "{0: 'plot'}", "description": "test model"}.items():
        entry = model.metadata_props.add()
        entry.key, entry.value = key, value
    onnx.save(model, path)
    return path


def user_models():
    return [item.id for item in model_library.scan() if item.scope == "user"]


@pytest.fixture
def library(tmp_path, monkeypatch):
    config = tmp_path / "用户 配置"
    monkeypatch.setenv("YZPT_CONFIG", str(config))
    monkeypatch.delenv("YZPT_MODELS", raising=False)
    return config / "models"


def test_install_reads_metadata_and_legacy_config(tmp_path, library):
    source = tmp_path / "旧 模型"
    source.mkdir()
    (source / "config.yaml").write_text(
        "type: yolo11_seg\ndisplay_name: 小区分割 V1\nnms_threshold: 0.3\n"
        "confidence_threshold: 0.5\nclasses:\n  - plot\n",
        "utf-8",
    )
    model = model_library.install(segmentation_onnx(source / "Plot Seg.onnx"))
    assert model.scope == "user" and model.available
    assert model.name == "小区分割 V1"
    assert model.architecture == "yolo11-seg"
    assert model.classes == ["plot"] and model.input_size == [256, 256]
    assert (model.confidence, model.iou) == (0.5, 0.3)
    assert model.path.startswith(str(library))
    assert user_models() == [model.id]
    # Re-installing the same weights is idempotent.
    assert model_library.install(source / "Plot Seg.onnx").id == model.id


def test_bundled_plot_model_is_listed():
    bundled = {item.id: item for item in model_library.scan() if item.scope == "bundled"}
    model = bundled["plot-yolo11x-seg-v1"]
    assert model.classes == ["plot"] and model.input_size == [960, 960]
    # Without `git lfs pull` the weights are a pointer file and must not be offered.
    if model.available:
        assert Path(model.path).stat().st_size == model.size_bytes


def test_rejects_non_segmentation_models(tmp_path, library):
    with pytest.raises(UserError, match="不是分割模型"):
        model_library.install(segmentation_onnx(tmp_path / "detect.onnx", task="detect"))
    with pytest.raises(UserError, match="ONNX"):
        model_library.install(tmp_path / "missing.onnx")


def test_invalid_or_escaping_manifests_are_skipped(tmp_path, library):
    for name, manifest in {
        "broken": "{",
        "escape": {
            "id": "escape",
            "name": "x",
            "file": "..\\..\\x.onnx",
            "sha256": "0" * 64,
            "source": "x",
        },
        "unsourced": {"id": "unsourced", "name": "x", "file": "x.onnx", "sha256": "0" * 64},
    }.items():
        folder = library / name
        folder.mkdir(parents=True)
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (folder / "model.json").write_text(text, "utf-8")
    assert user_models() == []


def test_api_lists_updates_and_removes(client, tmp_path, library):
    path = segmentation_onnx(tmp_path / "中文 模型.onnx")
    assert client.post("/api/v1/models:install", json={"path": str(path)}).status_code == 403
    client.app.state.access.grant(str(path))
    installed = client.post("/api/v1/models:install", json={"path": str(path)})
    assert installed.status_code == 200, installed.text
    identifier = installed.json()["id"]
    listed = [item["id"] for item in client.get("/api/v1/models").json()]
    assert identifier in listed
    assert client.delete(f"/api/v1/models/{identifier}").status_code == 204
    assert identifier not in [item["id"] for item in client.get("/api/v1/models").json()]
    assert client.delete("/api/v1/models/plot-yolo11x-seg-v1").status_code == 403
    assert client.delete(f"/api/v1/models/{identifier}").status_code == 404


def test_auto_label_by_model_id(client, observation, raster, tmp_path, library):  # noqa: F811
    model = model_library.install(segmentation_onnx(tmp_path / "plot.onnx"))
    client.app.state.access.grant(str(raster))
    imported = client.post(
        "/api/v1/datasets:import",
        json={
            "path": str(raster),
            "observation_id": observation["observation"]["id"],
            "kind": "raster",
        },
    )
    assert wait_job(client, imported.json()["id"])["state"] == "succeeded"
    dataset = client.get("/api/v1/datasets").json()[0]
    missing = client.post(
        "/api/v1/plots:auto-label", json={"dataset_id": dataset["id"], "model_id": "nope"}
    )
    assert missing.status_code == 404
    assert (
        client.post("/api/v1/plots:auto-label", json={"dataset_id": dataset["id"]}).status_code
        == 422
    )
    started = client.post(
        "/api/v1/plots:auto-label",
        json={"dataset_id": dataset["id"], "model_id": model.id, "device": "cpu"},
    )
    assert started.status_code == 200, started.text
    job = wait_job(client, started.json()["id"])
    assert job["state"] == "succeeded", job
    assert job["result"]["model"]["sha256"] == model.sha256
    assert job["result"]["pending"]["features"]
