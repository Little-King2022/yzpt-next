from __future__ import annotations

import hashlib
import json
from functools import lru_cache

from pyproj import CRS
from shapely.geometry import shape


def content_version(value) -> str:
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


@lru_cache(maxsize=128)
def _crs_definition(crs: str) -> str:
    return CRS.from_user_input(crs).to_wkt()


def geometry_version(geometry: dict, crs: str) -> str:
    return content_version([_crs_definition(crs), shape(geometry).normalize().wkb_hex])


def sampling_dependency(feature: dict, crs: str, geometry: dict, sampling_crs: str) -> dict:
    return {
        "geometry_version": geometry_version(feature["geometry"], crs),
        "sampling_geometry": geometry,
        "sampling_crs": sampling_crs,
        "plot_properties_version": content_version(feature["properties"]),
    }


def geometry_issue(record: dict, revision: int, current: str | None) -> str | None:
    if expected := record.get("geometry_version"):
        return "stale_geometry" if expected != current else None
    if record.get("plot_revision") != revision:
        return "stale_geometry"
    return None


def same_measurement_geometry(first: dict, second: dict) -> bool:
    if first.get("geometry_version") and second.get("geometry_version"):
        return first["geometry_version"] == second["geometry_version"]
    left, right = first.get("geometry_sha256"), second.get("geometry_sha256")
    return first.get("plot_revision") == second.get("plot_revision") and (
        not left or not right or left == right
    )
