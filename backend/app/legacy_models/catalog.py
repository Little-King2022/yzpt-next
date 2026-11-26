from __future__ import annotations

ALGORITHMS = {
    "tiller_count": {"name": "茎蘖模型检测", "task": "tiller_detection",
        "model_id": "tiller-yolo-detect-v1", "output_kind": "detection", "unit": "个"},
    "disease_detection": {"name": "病害目标检测", "task": "disease_detection",
        "model_id": "disease-yolo-detect-v1", "output_kind": "detection", "unit": "个"},
    "insect_detection": {"name": "虫害目标检测", "task": "insect_detection",
        "model_id": "insect-yolo-detect-v1", "output_kind": "detection", "unit": "个"},
    "phenology_stage": {"name": "物候期三分类", "task": "phenology_classification",
        "model_id": "phenology-yolo-cls-v1", "output_kind": "classification", "unit": "类别"},
    "growth_stage": {"name": "生育期八分类", "task": "growth_stage_classification",
        "model_id": "growth-resnet50-cls-v1", "output_kind": "classification", "unit": "类别"},
    "lodging": {"name": "倒伏灰度阈值法", "task": "lodging_heuristic",
        "model_id": None, "output_kind": "heuristic_mask", "unit": "%"},
    "semantic_coverage": {"name": "语义覆盖度", "task": "semantic_segmentation",
        "model_id": None, "output_kind": "semantic_coverage", "unit": "%"},
}

SEMANTIC_SLOT = "task:semantic_segmentation"

MEASUREMENT_LABELS = {
    "tiller_count": "茎蘖模型目标总数",
    "disease_detection": "病害模型目标总数（含正常类）",
    "insect_detection": "虫害模型目标总数",
}


def catalog() -> list[dict]:
    from ..model_library import default_model, scan

    models = {item.id: item for item in scan(task=None)}
    result = []
    for key, item in ALGORITHMS.items():
        model_id = item["model_id"]
        model = models.get(model_id)
        if key == "semantic_coverage":
            from .semantic import supports_model

            model_id = default_model(SEMANTIC_SLOT)
            model = models.get(model_id)
            available = any(supports_model(candidate) for candidate in models.values())
        else:
            available = model_id is None or bool(model and model.available)
        result.append({"id": key, **item, "model_id": model_id, "available": available,
                       "classes": model.classes if model else []})
    return result
