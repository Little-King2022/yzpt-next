"""DINOv3 feature identity, holdout boundaries and statistical evidence."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper
from PIL import Image

from app.core import Settings, UserError
from app.cv import applicability, dataset, embeddings, hub, service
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
    document, labelled, excluded = _read_probe(root, {"type": "directory", "directory": str(source)},
                                               10, locked, None, task_type="image_classification", classes=[])
    assert excluded == 1 and document["task_type"] is None and not labelled
    assert [item["file"] for item in document["images"]] == ["候选.png"]
    assert dataset.file_digest(root / document["images"][0]["blob"]) == document["images"][0]["sha256"]


def test_labelled_directory_uses_explicit_format(tmp_path):
    source = tmp_path / "已标注 探针"
    for name, color in [("甲", (220, 20, 20)), ("乙", (20, 220, 20))]:
        folder = source / name
        folder.mkdir(parents=True)
        Image.new("RGB", (64, 64), color).save(folder / "样本.png")
    document, labelled, excluded = _read_probe(
        tmp_path / "工坊", {"type": "directory", "directory": str(source), "format": "image_folder"},
        10, set(), None, task_type="image_classification", classes=["甲", "乙"],
    )
    assert excluded == 0
    assert document["classes"] == ["甲", "乙"]
    assert sorted(item["label"] for item in document["images"]) == [0, 1]
    assert labelled == {item["id"] for item in document["images"]}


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


def test_cached_probe_rejects_a_cache_miss_before_queueing(tmp_path, monkeypatch):
    ws = ModelOpsWorkspace(Settings(tmp_path / "探针 工坊")).ensure()
    try:
        task = ws.add("cv_task", {"name": "探针", "task_type": "image_classification"})
        request = ApplicabilityRequest(task_id=task["id"], directory=str(tmp_path), cached_only=True)
        jobs = SimpleNamespace(submit=lambda _kind, _title, params, **_: params)
        monkeypatch.setattr(service, "_devices", lambda _: ("cpu", "cpu"))
        monkeypatch.setattr(applicability, "_models", lambda *_: ([], 0))
        with pytest.raises(UserError) as error:
            applicability.submit_check(ws, jobs, request)
        assert error.value.code == "hub_download_required"

        base = {"revision": "a" * 40, "source": "modelscope"}

        def resolve(spec, *, settings, cached_only):
            assert cached_only and settings is ws.settings and spec.repo_id == embeddings.DEFAULT_REPO
            return base, tmp_path

        monkeypatch.setattr(applicability, "resolve_base", resolve)
        queued = applicability.submit_check(ws, jobs, request)
        assert queued["_cached_base"] == {"base": base, "folder": str(tmp_path)}
        approved = applicability.submit_check(ws, jobs, request.model_copy(update={"cached_only": False}))
        assert approved["_cached_base"] is None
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
    assert far.centroid_cosine_distance > near.centroid_cosine_distance
    assert domain_distance(reference, reference).centroid_cosine_distance == pytest.approx(0)
    assert domain_distance(reference, -reference).centroid_cosine_distance == pytest.approx(2)
    assert near == domain_distance(reference, reference[32:])
    assert too_small.shifted is None and too_small.mmd2 is None


def test_historical_cosine_field_is_reported_as_distance():
    data = Distance.model_validate({"reference_images": 22, "probe_images": 32, "centroid_cosine": 0.103})
    assert data.centroid_cosine_distance == 0.103
    assert "centroid_cosine" not in data.model_dump()
    assert data.model_dump()["centroid_cosine_distance"] == 0.103


@pytest.fixture
def dataset_probe(tmp_path, monkeypatch):
    pool = [{"id": f"tile-{index}", "sha256": f"{index:064x}", "blob": f"tile-{index}.png"}
            for index in range(162)]
    locked = pool[-2:]
    ordered = applicability.sample_images(pool[:-2], None)
    scores = {}

    def ref(name, document):
        relative = f"{name}.json"
        return {"id": name, "rel": relative, "sha256": dataset.write_document(tmp_path / relative, document)}

    source = {"type": "dataset", **ref("dataset", {"images": pool, "task_type": "image_classification"}),
              "revision": ref("revision", {"classes": ["穗"], "items": [
                  {"image_id": image["id"], "label": 0} for image in pool
              ]})}
    lock = {"snapshot": ref("locked-snapshot", {"images": locked}),
            "split": ref("locked-split", {"assignment": {image["id"]: "test" for image in locked}})}
    base = {"repo_id": embeddings.DEFAULT_REPO, "filename": "model.safetensors", "revision": "a" * 40,
            "sha256": "a" * 64, "size_bytes": 1, "source": "modelscope", "config_sha256": "b" * 64,
            "processor_sha256": "c" * 64, "features": 2,
            "preprocessing": {"type": "dinov3_square", "size": 64, "interpolation": "bilinear",
                              "mean": [0, 0, 0], "std": [1, 1, 1], "rgb_scale": "uint8 / 255", "version": 1}}
    monkeypatch.setattr(applicability, "resolve_base", lambda *_args, **_kwargs: (base, tmp_path))
    monkeypatch.setattr(applicability, "embed_items", lambda _root, images, *_, **__: (
        base, {image["id"]: [1.0, 0.0] for image in images}, {},
    ))
    monkeypatch.setattr(applicability, "cls_matrix", np.asarray)
    monkeypatch.setattr(applicability, "_examples", lambda *_: ([], {}))

    def score(_root, model, images, *_args):
        scores[model["id"]] = {image["id"] for image in images}
        return {"metrics": {"top1": 0.9}, "classes_present": ["穗"]}

    monkeypatch.setattr(applicability, "_score_model", score)

    def run(independent_by_model, limit=128, *, labels=True):
        models = []
        for name, independent in independent_by_model.items():
            fitted = [image for image in ordered if image["id"] not in independent]
            path = tmp_path / f"{name}.onnx"
            path.touch()
            models.append({"id": name, "name": name, "source": "library", "task": "image_classification",
                           "path": str(path), "reference": {
                               "snapshot": ref(f"{name}-snapshot", {"images": fitted + locked}),
                               "split": ref(f"{name}-split", {"assignment": {
                                   **{image["id"]: "val" if index % 2 else "train"
                                      for index, image in enumerate(fitted)},
                                   **{image["id"]: "test" for image in locked},
                               }}),
                           }})
        probe_source = source
        if labels is not True:
            probe_source = source | {"revision": ref("partial-labels", {"classes": ["穗"], "items": [
                {"image_id": image["id"], "label": 0} for image in pool if labels and image["id"] in labels
            ]})}
        payload = applicability.run_check(tmp_path, {
            "_job_id": "probe", "request": {"task_id": "task", "dataset_id": "dataset", "max_images": limit},
            "source": probe_source,
            "models": models, "locked_splits": [lock], "task_type": "image_classification",
            "classes": ["穗"], "runner_device": "cpu", "omitted_library_models": 0,
        }, lambda *_: None, None)
        return payload["applicability"]

    return ordered, scores, run


@pytest.mark.parametrize("available", [20, 26])
def test_dataset_samples_independent_images_before_the_128_image_cap(dataset_probe, available):
    ordered, scores, run = dataset_probe
    independent = {image["id"] for image in ordered[:19] + ordered[128:128 + available - 19]}
    assert sum(image["id"] in independent for image in ordered[:128]) == 19
    report = run({"library": independent})
    evidence = report["models"][0]
    assert report["locked_images_excluded"] == 2
    assert report["independent_images_available"] == evidence["independent_images_available"] == available
    assert evidence["scored_images"] == evidence["distance"]["probe_images"] == available
    assert evidence["distance_overlap_images"] == 0
    assert scores["library"] == independent
    assert report["verdict"] == "use_directly"


@pytest.mark.parametrize("available", [0, 2, 19])
def test_dataset_keeps_insufficient_independence_and_distance_fallback_out_of_scoring(dataset_probe, available):
    ordered, scores, run = dataset_probe
    independent = {image["id"] for image in ordered[:available]}
    report = run({"library": independent})
    evidence = report["models"][0]
    assert report["independent_images_available"] == evidence["independent_images_available"] == available
    assert evidence["scored_images"] == available
    assert evidence["distance_overlap_images"] == max(0, 4 - available)
    assert evidence["distance"]["probe_images"] == max(4, available)
    assert scores.get("library", set()) == independent
    assert report["labelled_images"] == available
    assert (report["verdict"], report["reason"]) == ("needs_annotation", "insufficient_independent_labels")


def test_dataset_prefers_common_images_and_fills_each_models_independent_budget(dataset_probe):
    ordered, scores, run = dataset_probe
    common = {image["id"] for image in ordered[-5:]}
    first = common | {image["id"] for image in ordered[:30]}
    second = common | {image["id"] for image in ordered[30:60]}
    report = run({"first": first, "second": second}, limit=20)
    assert report["independent_images_available"] == 5
    for model, eligible in [("first", first), ("second", second)]:
        assert common <= scores[model] <= eligible
        assert len(scores[model]) == 20
    assert report["image_count"] == 35
    assert [item["independent_images_available"] for item in report["models"]] == [35, 35]


def test_unlabelled_dataset_reports_independence_and_distance_without_scores(dataset_probe):
    ordered, scores, run = dataset_probe
    report = run({"library": {image["id"] for image in ordered[:25]}}, labels=False)
    evidence = report["models"][0]
    assert evidence["independent_images_available"] == 25 and evidence["distance"]["probe_images"] == 25
    assert not scores and "metrics" not in evidence and report["labelled_images"] == 0
    assert report["verdict"] == "needs_annotation"


def test_mostly_unlabelled_dataset_retains_distance_and_scores_only_usable_labels(dataset_probe):
    ordered, scores, run = dataset_probe
    independent = {image["id"] for image in ordered[:90]}
    labelled_independent = ordered[89]["id"]
    labelled = {labelled_independent, ordered[-1]["id"], "tile-160"}
    report = run({"library": independent}, labels=labelled)
    evidence = report["models"][0]
    distance = evidence["distance"]
    assert report["image_count"] == distance["probe_images"] == 90
    assert distance["comparison_images"] >= 4 and "mmd2" in distance and "mmd2_p95" in distance
    assert distance["shifted"] is False
    assert report["labelled_images"] == evidence["scored_images"] == 1
    assert scores["library"] == {labelled_independent}
    assert evidence["metrics"]["top1"] == 0.9
    assert (report["verdict"], report["reason"]) == ("needs_annotation", "insufficient_labels")

    capped = run({"library": independent}, limit=8, labels=labelled)
    assert capped["models"][0]["distance"]["probe_images"] == 8
    assert capped["labelled_images"] == 1 and scores["library"] == {labelled_independent}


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
