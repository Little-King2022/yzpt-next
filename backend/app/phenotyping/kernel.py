from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from rasterio.errors import WindowError
from rasterio.features import geometry_mask, geometry_window
from rasterio.warp import transform_geom
from rasterio.windows import Window
from shapely.geometry import Polygon, shape

from .catalog import ALGORITHMS


@dataclass
class Summary:
    count: int = 0
    total: float = 0
    squared: float = 0
    minimum: float = math.inf
    maximum: float = -math.inf

    def add(self, values: np.ndarray) -> None:
        values = values[np.isfinite(values)].astype("float64", copy=False)
        if not values.size:
            return
        self.count += int(values.size)
        self.total += float(values.sum(dtype=np.float64))
        self.squared += float(np.square(values).sum(dtype=np.float64))
        self.minimum = min(self.minimum, float(values.min()))
        self.maximum = max(self.maximum, float(values.max()))

    def result(self) -> dict:
        if not self.count:
            return {"mean": None, "min": None, "max": None, "std": None, "count": 0}
        mean = self.total / self.count
        return {"mean": mean, "min": self.minimum, "max": self.maximum,
                "std": math.sqrt(max(0, self.squared / self.count - mean * mean)),
                "count": self.count}


def windows(window: Window, size: int = 512):
    left, top = int(window.col_off), int(window.row_off)
    right, bottom = left + int(window.width), top + int(window.height)
    for row in range(top, bottom, size):
        for col in range(left, right, size):
            yield Window(col, row, min(size, right - col), min(size, bottom - row))


def calculate(source, window: Window, params: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    algorithms = params["algorithms"]
    roles = params["band_map"]
    indexes = sorted(set(roles.values()) | set(params.get("_expression_bands", [])) | (
        {params["zonal_band"]} if "zonal_stats" in algorithms else set()))
    raw = source.read(indexes, window=window, masked=True).astype("float64")
    arrays, valid = {}, {}
    for offset, band in enumerate(indexes):
        arrays[band] = np.asarray(raw[offset].data) * source.scales[band - 1]
        arrays[band] = arrays[band] + source.offsets[band - 1]
        valid[band] = ~np.ma.getmaskarray(raw[offset]) & np.isfinite(arrays[band])
    output = {}
    for algorithm in algorithms:
        if algorithm == "panicle_count":
            continue
        if algorithm == "band_math":
            from .expression import evaluate_expression

            output[algorithm] = evaluate_expression(params["expression"], arrays, valid)
            continue
        if algorithm == "zonal_stats":
            index = params["zonal_band"]
            output[algorithm] = arrays[index], valid[index]
            continue
        required = ALGORITHMS[algorithm]["required_bands"]
        values = {role: arrays[roles[role]] for role in required}
        mask = np.logical_and.reduce([valid[roles[role]] for role in required])
        if algorithm in {"coverage", "exg", "vari"}:
            red, green, blue = values["red"], values["green"], values["blue"]
            total = red + green + blue
            mask &= (red >= 0) & (green >= 0) & (blue >= 0) & (total > 0)
            if params["shadow_threshold"] > 0:
                mask &= total / 3 >= params["shadow_threshold"]
            numerator, denominator = ((green - red, green + red - blue)
                                      if algorithm == "vari" else (2 * green - red - blue, total))
        else:
            first, second = (values[role] for role in required)
            numerator, denominator = first - second, first + second
        mask &= np.abs(denominator) > 1e-12
        result = np.zeros(numerator.shape, dtype="float64")
        np.divide(numerator, denominator, out=result, where=mask)
        mask &= np.isfinite(result)
        if algorithm == "coverage":
            result = (result > params["threshold"]).astype("float64")
        output[algorithm] = result, mask
    return output


def summarize_plot(source, feature: dict, crs: str, params: dict, *, geometry: dict | None = None) -> dict:
    if geometry is None:
        geometry = transform_geom(crs, source.crs, feature["geometry"])
    raster_footprint = Polygon([source.transform * corner for corner in [
        (0, 0), (source.width, 0), (source.width, source.height), (0, source.height)]])
    partial_coverage = not raster_footprint.buffer(min(source.res) * 1e-7).covers(shape(geometry))
    summaries = {key: Summary() for key in params["algorithms"] if key != "panicle_count"}
    if not summaries:
        return {}
    footprint_count = 0
    try:
        extent = geometry_window(source, [geometry])
    except WindowError:
        return {key: summary.result() | {"qc": ["outside_raster"],
                                        "vegetation_pixel_count": None,
                                        "valid_pixel_count": 0}
                for key, summary in summaries.items()}
    for window in windows(extent):
        inside = geometry_mask([geometry], (int(window.height), int(window.width)),
                               source.window_transform(window), invert=True, all_touched=False)
        footprint_count += int(inside.sum())
        for key, (values, mask) in calculate(source, window, params).items():
            summaries[key].add(values[mask & inside])
    results = {}
    for key, summary in summaries.items():
        stats = summary.result()
        flags = []
        if not summary.count:
            flags.append("no_valid_pixels" if footprint_count else "empty_pixel_footprint")
        elif summary.count < params["min_valid_pixels"]:
            flags.append("low_pixel_count")
        if partial_coverage:
            flags.append("partial_raster_coverage")
        if key == "band_math" and not params.get("formula_source", "").strip():
            flags.append("custom_formula_unvalidated")
        if footprint_count and summary.count < footprint_count * 0.5:
            flags.append("high_invalid_fraction")
        vegetation = int(round(summary.total)) if key == "coverage" else None
        if key == "coverage" and summary.count:
            # Pixel summary remains binary in the raster; measurements use percentage units.
            stats = {name: value * 100 if name != "count" and value is not None else value
                     for name, value in stats.items()}
        results[key] = stats | {"qc": flags, "valid_pixel_count": summary.count,
                               "vegetation_pixel_count": vegetation}
    return results
