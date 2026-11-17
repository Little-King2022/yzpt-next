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
}

MEASUREMENT_LABELS = {
    "tiller_count": "茎蘖模型目标总数",
    "disease_detection": "病害模型目标总数（含正常类）",
    "insect_detection": "虫害模型目标总数",
}


def catalog() -> list[dict]:
    from ..model_library import scan

    models = {item.id: item for item in scan(task=None)}
    return [dict(id=key, **item,
                 available=item["model_id"] is None or bool(
                     item["model_id"] in models and models[item["model_id"]].available),
                 classes=models[item["model_id"]].classes if item["model_id"] in models else [])
            for key, item in ALGORITHMS.items()]
