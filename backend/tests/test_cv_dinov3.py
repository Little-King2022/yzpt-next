"""DINOv3 feature identity, holdout boundaries and statistical evidence."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper
from PIL import Image

from app.core import Settings
from app.cv import dataset, embeddings, hub, service
from app.cv.applicability import (
    ApplicabilityRequest,
    Distance,
    ModelEvidence,
    _read_probe,
    domain_distance,
    verdict_for,
)
from app.cv.onnx_probe import ProbeModel
from app.cv.workspace import ModelOpsWorkspace


def test_feature_identity_uses_revision_pixels_and_preprocessing():
    base = {"repo_id": embeddings.DEFAULT_REPO, "revision": "a" * 40, "sha256": "b" * 64,
            "preprocessing": {"type": "dinov3_square", "size": 224, "version": 1}}
    original = embeddings.feature_key(base, "c" * 64)
    assert original == embeddings.feature_key(base | {"irrelevant": "label"}, "c" * 64)
    variants = [base | {"revision": "d" * 40}, base | {"repo_id": "other"},
                base | {"preprocessing": base["preprocessing"] | {"size": 112}},
                base | {"preprocessing": base["preprocessing"] | {"version": 2}}]
    assert all(embeddings.feature_key(item, "c" * 64) != original for item in variants)
    assert embeddings.feature_key(base, "e" * 64) != original


def test_resolve_base_pins_companions_to_weight_source(tmp_path, monkeypatch):
    files = {
        "config.json": {"model_type": "dinov3_vit", "patch_size": 16, "hidden_size": 384},
        "preprocessor_config.json": {"resample": 2, "image_mean": [0.485, 0.456, 0.406],
                                     "image_std": [0.229, 0.224, 0.225]},
    }
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content), "utf-8")
    (tmp_path / "model.safetensors").write_bytes(b"fixture")
    calls = []
    pinned = "a" * 40

    def download(_settings, repo_id, filename, revision=None, *, source=None, cancel=None):
        calls.append((filename, revision, source))
        path = tmp_path / filename
        return hub.HubFile(repo_id=repo_id, filename=filename, revision=pinned, source="modelscope",
                           sha256=dataset.file_digest(path), size_bytes=path.stat().st_size, path=str(path))

    monkeypatch.setattr(hub, "download", download)
    base, folder = embeddings.resolve_base(embeddings.FeatureSpec(imgsz=112))
    assert folder == tmp_path
    assert calls == [("model.safetensors", None, None), ("config.json", pinned, "modelscope"),
                     ("preprocessor_config.json", pinned, "modelscope")]
    spec = embeddings.spec_for_base(base)
    assert spec.source == "modelscope" and spec.revision == pinned and spec.imgsz == 112
    assert embeddings.resolve_base(spec, base)[0] == base


def test_feature_job_reads_only_train_and_validation(tmp_path, monkeypatch):
    root = tmp_path / "工坊 特征"
    snapshot = [{"id": key, "sha256": key} for key in ("a", "b", "c")]
    snap_digest = dataset.write_document(root / "snapshot.json", {"images": snapshot})
    split_digest = dataset.write_document(root / "split.json", {"assignment": {
        "a": "train", "b": "val", "c": "test",
    }})
    processed = []

    def extract(_root, images, _spec, _directory, **_kwargs):
        processed.extend(image["id"] for image in images)
        return {"repo_id": embeddings.DEFAULT_REPO}, {name: {"key": name} for name in processed}, {
            "extracted": 1, "cache_hits": 1, "unique_images": len(images),
        }

    monkeypatch.setattr(embeddings, "embed_items", extract)
    result = embeddings.extract_split(root, {
        "_job_id": "job", "snapshot_ref": {"id": "snap", "rel": "snapshot.json", "sha256": snap_digest},
        "split_ref": {"id": "split", "rel": "split.json", "sha256": split_digest},
        "spec": {}, "runner_device": "cpu", "patches": True,
    }, lambda *_: None, None)
    report = result["feature_set"]
    index = dataset.read_document(root / next(iter(result["staged"])), report["manifest_sha256"])
    assert processed == ["a", "b"]
    assert index["keys"] == {"a": "a", "b": "b"}
    assert index["image_count"] == 2
    assert index["job_id"] == "job" and index["id"] != "job"


def test_unlabelled_directory_excludes_locked_images_by_digest(tmp_path):
    source = tmp_path / "外部 探针"
    source.mkdir()
    for name, color in [("锁定.png", (220, 20, 20)), ("候选.png", (20, 220, 20))]:
        Image.new("RGB", (64, 64), color).save(source / name)
    locked = {dataset.file_digest(source / "锁定.png")}
    root = tmp_path / "本地 工坊"
    document, excluded = _read_probe(root, {"type": "directory", "directory": str(source)},
                                     10, locked, None, task_type="image_classification", classes=[])
    assert excluded == 1 and document["task_type"] is None
    assert [item["file"] for item in document["images"]] == ["候选.png"]
    assert dataset.file_digest(root / document["images"][0]["blob"]) == document["images"][0]["sha256"]


def test_labelled_directory_uses_explicit_format(tmp_path):
    source = tmp_path / "已标注 探针"
    for name, color in [("甲", (220, 20, 20)), ("乙", (20, 220, 20))]:
        folder = source / name
        folder.mkdir(parents=True)
        Image.new("RGB", (64, 64), color).save(folder / "样本.png")
    document, excluded = _read_probe(
        tmp_path / "工坊", {"type": "directory", "directory": str(source), "format": "image_folder"},
        10, set(), None, task_type="image_classification", classes=["甲", "乙"],
    )
    assert excluded == 0
    assert document["classes"] == ["甲", "乙"]
    assert sorted(item["label"] for item in document["images"]) == [0, 1]


def test_valid_feature_cache_skips_runtime_start(tmp_path, monkeypatch):
    root = tmp_path / "缓存 数据"
    image = {"id": "image", "blob": "source.png", "sha256": "b" * 64}
    base = {"repo_id": embeddings.DEFAULT_REPO, "revision": "a" * 40, "sha256": "c" * 64,
            "features": 8, "preprocessing": {"type": "dinov3_square", "size": 64, "version": 1}}
    key = embeddings.feature_key(base, image["sha256"])
    folder = root / "features" / "sha256" / key[:2]
    folder.mkdir(parents=True)
    np.save(folder / f"{key}.cls.npy", np.ones(8, dtype=np.float32))
    np.save(folder / f"{key}.patch.npy", np.ones((16, 8), dtype=np.float32))

    def unexpected(*_args, **_kwargs):
        pytest.fail("A fully cached request started the runner")

    monkeypatch.setattr(embeddings.runtime, "run_operation", unexpected)
    _, rows, counts = embeddings.embed_items(
        root, [image], embeddings.FeatureSpec(imgsz=64), root / "logs", device="cpu", patches=True,
        progress=lambda *_: None, cancel=None, resolved=(base, root / "base"),
    )
    assert counts == {"extracted": 0, "cache_hits": 1, "unique_images": 1}
    np.testing.assert_allclose(embeddings.cls_matrix([rows["image"]]), np.ones((1, 8)) / np.sqrt(8))


def test_publication_keeps_job_and_p4_result_as_distinct_entities(tmp_path):
    ws = ModelOpsWorkspace(Settings(tmp_path / "验收 工坊")).ensure()
    try:
        for operation, kind, key, extra in (
            ("dinov3_features", "cv_feature_set", "feature_set", {"base": {"repo_id": embeddings.DEFAULT_REPO}}),
            ("applicability", "cv_applicability", "applicability", {"verdict": "needs_annotation"}),
        ):
            job = ws.add("job", {"name": operation})
            record = {"id": f"result-{job['id']}", "job_id": job["id"], **extra}
            with ws.session() as session:
                service.publish_cv(ws, session, job["id"], {"params": {"task_id": "task"}},
                                   {"op": operation, key: record})
            assert ws.get(kind, record["id"])["data"]["job_id"] == job["id"]
            assert ws.get("job", job["id"])["name"] == operation
    finally:
        ws.close()


def test_domain_reference_threshold_detects_shift():
    rng = np.random.default_rng(123)
    reference = rng.normal(0, 0.08, (64, 12))
    reference[:, 0] += 1
    reference /= np.linalg.norm(reference, axis=1, keepdims=True)
    near = domain_distance(reference, reference[32:].copy())
    far = domain_distance(reference, -reference[32:])
    too_small = domain_distance(reference[:4], reference[32:])
    assert near.shifted is False
    assert far.shifted and far.mmd2 > far.mmd2_p95
    assert far.centroid_cosine > near.centroid_cosine
    assert near == domain_distance(reference, reference[32:])
    assert too_small.shifted is None and too_small.mmd2 is None


@pytest.mark.parametrize(
    ("labelled", "score", "shifted", "scored", "present", "expected"),
    [(0, None, False, 0, [], "needs_annotation"),
     (24, 0.95, False, 24, ["甲", "乙"], "use_directly"),
     (24, 0.95, True, 24, ["甲", "乙"], "fine_tune"),
     (24, 0.88, None, 24, ["甲", "乙"], "fine_tune"),
     (24, 0.2, True, 24, ["甲", "乙"], "train_new"),
     (24, 0.95, False, 8, ["甲", "乙"], "needs_annotation"),
     (24, 0.95, False, 24, ["甲"], "needs_annotation")],
)
def test_verdict_uses_scores_independence_class_coverage_and_domain(labelled, score, shifted, scored, present, expected):
    evidence = ModelEvidence(
        id="model", name="模型", source="library", scored_images=scored,
        classes_present=present, distance=Distance(reference_images=40, probe_images=24, shifted=shifted),
        metrics={"top1": score} if score is not None else None,
    )
    verdict, _, _ = verdict_for([evidence], "top1", 0.8, 20, ["甲", "乙"], labelled)
    assert verdict == expected
    assert ("metrics" in evidence.model_dump()) == (score is not None)


def test_application_onnx_scores_with_reordered_probe_labels(tmp_path):
    # The output channels are the actual means of R, G and B, in model class order.
    graph = helper.make_graph(
        [helper.make_node("ReduceMean", ["images"], ["logits"], axes=[2, 3], keepdims=0)],
        "probe", [helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, 64, 64])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, [1, 3])],
    )
    onnx_path = tmp_path / "中文 模型.onnx"
    onnx.save(helper.make_model(graph, ir_version=8, opset_imports=[helper.make_opsetid("", 17)]), onnx_path)
    preprocessing = {"type": "dinov3_square", "size": 64, "interpolation": "bilinear",
                     "mean": [0, 0, 0], "std": [1, 1, 1]}
    model = ProbeModel(onnx_path, "image_classification", ["红", "绿", "蓝"], preprocessing, "dinov3")
    images = []
    for index, color in enumerate([(0, 0, 255), (255, 0, 0), (0, 255, 0)]):
        blob = f"中文 {index}.png"
        Image.new("RGB", (25, 27), color).save(tmp_path / blob)
        images.append({"blob": blob, "label": index})
    assert model.score(tmp_path, images, ["蓝", "红", "绿"], None) == {
        "metrics": {"top1": 1.0, "top5": 1.0}, "classes_present": ["蓝", "红", "绿"],
    }


def test_probe_source_request_requires_one_source_and_directory_format(tmp_path: Path):
    assert ApplicabilityRequest(task_id="task", directory=str(tmp_path), directory_format="image_folder").directory
    with pytest.raises(ValueError):
        ApplicabilityRequest(task_id="task", snapshot_id="snapshot", dataset_id="dataset")
    with pytest.raises(ValueError):
        ApplicabilityRequest(task_id="task", dataset_id="dataset", directory_format="image_folder")
