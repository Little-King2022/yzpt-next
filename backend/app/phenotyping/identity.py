"""Stable, read-compatible identities for measurements and their methods."""

import ast
import hashlib
import json
from functools import lru_cache

from .catalog import ALGORITHMS


def measurement_unit(row: dict) -> str:
    unit = (row.get("unit") or "").strip()
    algorithm = row["trait"]
    if not unit and ALGORITHMS.get(algorithm, {}).get("unit") == "1":
        return "1"
    return unit


def _digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@lru_cache(maxsize=256)
def _formula(expression: str) -> str | None:
    try:
        return ast.dump(ast.parse(expression.strip(), mode="eval"), include_attributes=False)
    except (SyntaxError, ValueError, RecursionError):
        return None


def measurement_identity(row: dict) -> dict[str, str]:
    algorithm = row["trait"]
    params = row.get("params", {})
    unit = measurement_unit(row)
    variable = algorithm
    source = row.get("dataset_id") or row.get("job_id")
    if algorithm == "band_math":
        formula = _formula(params.get("expression") or "")
        variable = f"formula-{_digest([formula, unit])[:24]}" if formula and unit else (
            f"legacy-{_digest([algorithm, row.get('job_id')])[:24]}"
        )
    elif algorithm == "zonal_stats":
        # Dataset roles alone do not establish the same physical quantity or vertical datum.
        variable = f"zonal-{_digest([source, params.get('zonal_band', 1), unit])[:24]}"
    elif algorithm.startswith(("semantic_coverage:", "semantic_area:")):
        variable = f"semantic-{_digest([algorithm, row.get('class_label'), row.get('sampling_scope')])[:24]}"
    elif not unit:
        variable = f"legacy-{_digest([algorithm, row.get('job_id')])[:24]}"

    settings = {"min_valid_pixels": params.get("min_valid_pixels", 10)}
    if algorithm in {"coverage", "exg", "vari"}:
        settings["shadow_threshold"] = float(params.get("shadow_threshold", 0))
    if algorithm == "coverage":
        settings["threshold"] = float(params.get("threshold", 0))
    if algorithm == "plant_height":
        settings["ground_method"] = params["ground_method"]
    if algorithm == "panicle_count":
        settings |= {"confidence": params.get("detection_confidence", 0.1),
                     "iou": params.get("detection_iou", 0.5)}
    if algorithm == "band_math":
        settings["formula_source"] = (params.get("formula_source") or "").strip()
        bands = row.get("band_semantics") or {}
        settings["band_semantics"] = bands
        if not bands or any(not item.get("role") or not item.get("unit") for item in bands.values()):
            settings["unconfirmed_source"] = source
    if algorithm.startswith(("semantic_coverage:", "semantic_area:")):
        sampling = params["semantic_sampling"]
        settings.update({key: sampling[key] for key in
                         ("training_gsd_cm", "overlap_pixels", "rgb_scaling")})
        settings["band_map"] = params["band_map"]
    elif algorithm not in {"coverage", "exg", "vari", "ndvi", "gndvi", "ndre",
                          "panicle_count", "band_math", "zonal_stats", "plant_height"}:
        settings["params"] = params

    method = _digest([algorithm, row.get("algorithm_version"), variable, unit,
                      row.get("sample_unit", "pixel"), settings,
                      (row.get("model") or {}).get("sha256")])
    return {"variable_id": variable, "method_signature": method,
            "analysis_key": f"v-{_digest([variable, method])}"}


def latest_complete_jobs(rows: list[dict], selector: str) -> list[dict]:
    """Rows are in publication order, with consecutive records per committed Job."""
    latest = {(row["observation_id"], row[selector]): row["job_id"] for row in rows}
    return [row for row in rows if row["job_id"] == latest[(row["observation_id"], row[selector])]]
