"""Windowed optical calibration on the native grid. Output values are physical float32."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.windows import Window

from ..core import UserError
from .kernel import declared_band_units

_TILE = 512
_RADIANCE_UNIT = "W m-2 sr-1 um-1"
Progress = Callable[[float, str], None]


def supported_inputs(role: str | None, quantity: str | None, units: list[str | None]) -> list[str]:
    """Restrict declared physical quantities only where raster metadata provides evidence."""
    if role in {
        "dsm",
        "dtm",
        "canopy_height",
        "plot_mask",
        "semantic_class_mask",
        "phenotype_index",
        "thermal",
    }:
        return []
    allowed = {"digital_number", "toa_reflectance", "radiance"}
    if quantity:
        allowed.intersection_update({quantity})
    for declared in units:
        unit = unicodedata.normalize("NFKC", declared or "").strip().casefold()
        if unit in {
            "m",
            "meter",
            "metre",
            "cm",
            "mm",
            "ft",
            "feet",
            "k",
            "kelvin",
            "°c",
            "celsius",
            "degree celsius",
            "%",
            "percent",
        }:
            return []
        if unit in {"dn", "digital number", "digital_number", "count", "counts"}:
            allowed.intersection_update({"digital_number"})
        elif unit == "reflectance":
            allowed.intersection_update({"toa_reflectance"})
        elif unit in {"1", "unitless"}:
            allowed.discard("radiance")
        elif "radiance" in unit or unit.startswith(("w ", "w/", "w·", "w(", "mw", "μw", "uw")):
            compact = unit.replace("μ", "u").replace("−", "-").replace(" ", "")
            # 6S coefficients multiply radiance expressed per square metre and per micrometre.
            if "nm" in compact or "cm" in compact or compact.startswith(("mw", "uw")):
                return []
            allowed.intersection_update({"radiance"})
    return sorted(allowed)


def _windows(src) -> Iterator[Window]:
    for row in range(0, src.height, _TILE):
        for col in range(0, src.width, _TILE):
            yield Window(col, row, min(_TILE, src.width - col), min(_TILE, src.height - row))


def _read(src, band: int, window: Window, alpha: int | None) -> np.ndarray:
    raster = src.read(band, window=window, masked=True, out_dtype="float64")
    data = raster.filled(np.nan)
    if alpha is not None:
        data[src.read(alpha, window=window) == 0] = np.nan
    data[~np.isfinite(data)] = np.nan
    return data


def _vector(values, name: str, count: int) -> np.ndarray:
    v = np.asarray(values, dtype=np.float64)
    if v.shape != (count,) or not np.isfinite(v).all():
        raise UserError(
            f"{name}需要为每个光谱波段提供一个有限数值（共 {count} 个）",
            "invalid_band_coefficients",
        )
    return v


def _calibrations(params: dict, count: int) -> list[dict]:
    method = params["method"]
    if method == "dos1":
        return [{} for _ in range(count)]
    if method == "sixs_coefficients":
        xa, xb, xc = (_vector(params[key], key, count) for key in ("xa", "xb", "xc"))
        if np.any(xa <= 0) or np.any(xc < 0) or np.any(xc > 1):
            raise UserError(
                "6S 的 xa 须为正数，球面反照率 xc 须在 0 到 1 之间", "invalid_sixs_coefficients"
            )
        return [dict(xa=float(a), xb=float(b), xc=float(c)) for a, b, c in zip(xa, xb, xc)]
    if method == "gain_offset":
        gains = _vector(params["gains"], "增益", count)
        offsets = _vector(params["offsets"], "偏移", count)
        if np.any(gains <= 0):
            raise UserError("各波段的辐射定标增益须为正数", "invalid_calibration_gain")
        return [
            dict(gain=float(gain), offset=float(offset)) for gain, offset in zip(gains, offsets)
        ]
    if method != "empirical_line":
        raise UserError("校正方法无效", "invalid_correction_method")

    panels = params["panels"]
    if len(panels) < 2:
        raise UserError("经验线法至少需要两块标定板", "invalid_calibration_panels")
    dns = np.array([_vector(p["dn"], "标定板 DN", count) for p in panels])
    reflectances = np.array([_vector(p["reflectance"], "标定板反射率", count) for p in panels])
    if np.any((reflectances < 0) | (reflectances > 1)):
        raise UserError("标定板反射率须使用 0 到 1 的比例值", "invalid_calibration_panels")

    bands = []
    for index, (dn, rho) in enumerate(zip(dns.T, reflectances.T), 1):
        centered = dn - dn.mean()
        if np.ptp(dn) <= np.finfo(float).eps * max(1.0, np.abs(dn).max()):
            raise UserError(f"第 {index} 波段的标定板 DN 缺少差异", "degenerate_calibration")
        gain = float(centered @ (rho - rho.mean()) / (centered @ centered))
        offset = float(rho.mean() - gain * dn.mean())
        if not math.isfinite(gain) or not math.isfinite(offset) or gain <= 0:
            raise UserError(
                f"第 {index} 波段标定板无法拟合正增益，请核对板值对应关系", "degenerate_calibration"
            )
        residuals = rho - (gain * dn + offset)
        bands.append(
            dict(
                gain=gain,
                offset=offset,
                panel_count=len(dn),
                fit_rmse=float(np.sqrt(np.mean(residuals**2))),
                min_panel_dn=float(dn.min()),
                max_panel_dn=float(dn.max()),
            )
        )
    return bands


def _dark_value(src, band: int, alpha: int | None, percentile: float, progress: Callable) -> float:
    """Select the exact nearest rank in stored values with bounded histograms.

    Byte/short rasters need one pass. Wider types use stable IEEE float64
    order keys and narrow the selected bucket by 16 bits on each pass.
    Positive GDAL scales preserve rank, so decode the selected value once.
    """
    dtype = np.dtype(src.dtypes[band - 1])
    short = dtype.kind in "iu" and dtype.itemsize <= 2
    passes = 1 if short else 4
    sign_bit = np.uint64(1 << 63)
    window_count = math.ceil(src.width / _TILE) * math.ceil(src.height / _TILE)
    prefix = 0
    rank = 0
    for step in range(passes):
        hist = np.zeros(65536, dtype=np.int64)
        shift = 48 - 16 * step
        for i, window in enumerate(_windows(src)):
            data = _read(src, band, window, alpha)
            valid = data[np.isfinite(data)]
            if short:
                bins = valid.astype(np.int64) - np.iinfo(dtype).min
            else:
                bits = valid.view(np.uint64)
                keys = np.where(bits & sign_bit, ~bits, bits ^ sign_bit)
                if step:
                    keys = keys[(keys >> (shift + 16)) == prefix]
                bins = ((keys >> shift) & 65535).astype(np.int64)
            if bins.size:
                hist += np.bincount(bins, minlength=65536)
            progress((step + (i + 1) / window_count) / passes)
        if step == 0:
            n = int(hist.sum())
            if n == 0:
                raise UserError(f"第 {band} 波段没有有效暗目标样本", "empty_correction_band")
            rank = max(1, math.ceil(n * percentile / 100.0))
        cumulative = hist.cumsum()
        digit = int(np.searchsorted(cumulative, rank))
        if short:
            return float(digit + int(np.iinfo(dtype).min))
        if digit > 0:
            rank -= int(cumulative[digit - 1])
        prefix = (prefix << 16) | digit

    key = np.uint64(prefix)
    bits = key ^ sign_bit if key & sign_bit else ~key
    return float(bits.view(np.float64))


def _check_physical_input(src, indexes: list[int], quantity: str) -> None:
    tag = src.tags().get("YZPT_QUANTITY")
    if tag and tag != quantity:
        raise UserError("影像已登记的物理量与本次校正输入不一致", "quantity_mismatch")
    for band in indexes:
        scale, offset = src.scales[band - 1], src.offsets[band - 1]
        if not math.isfinite(scale) or scale <= 0 or not math.isfinite(offset):
            raise UserError(f"第 {band} 波段的比例因子或偏移无效", "invalid_band_scale")
        if (
            quantity == "toa_reflectance"
            and np.dtype(src.dtypes[band - 1]).kind in "iu"
            and scale >= 1
        ):
            raise UserError(
                f"第 {band} 波段为整数影像，缺少将其转换到反射率范围的比例因子。请先做辐射定标",
                "invalid_toa_reflectance",
            )


def correct(source: Path, output: Path, params: dict, progress: Progress) -> dict:
    """Write a staged, georeferenced GeoTIFF and return JSON-safe method evidence."""
    method = params["method"]
    atmospheric = params["tool"] == "atmospheric"
    quantity = params["output_quantity"] if method == "gain_offset" else "surface_reflectance"
    input_quantity = params["input_quantity"] if atmospheric else "digital_number"
    unit = _RADIANCE_UNIT if quantity == "radiance" else "1"
    if source.resolve() == output.resolve():
        raise UserError("校正结果不能覆盖输入影像", "invalid_output")
    with TemporaryDirectory(dir=output.parent) as folder, rasterio.open(source) as src:
        alpha = next(
            (b for b, color in zip(src.indexes, src.colorinterp) if color == ColorInterp.alpha),
            None,
        )
        indexes = [b for b in src.indexes if b != alpha]
        if (
            not indexes
            or ColorInterp.palette in src.colorinterp
            or any(np.dtype(src.dtypes[b - 1]).kind not in "iuf" for b in indexes)
        ):
            raise UserError("校正需要实数光谱波段", "invalid_spectral_raster")
        units = declared_band_units(src)
        metadata = params.get("_source_metadata", {})
        if input_quantity not in supported_inputs(
            metadata.get("data_role"),
            metadata.get("physical_quantity") or src.tags().get("YZPT_QUANTITY"),
            [units[b - 1] for b in indexes],
        ):
            raise UserError("影像标注的单位或物理量不适用于本次光学校正", "quantity_mismatch")
        coefficients = _calibrations(params, len(indexes))
        if atmospheric:
            _check_physical_input(src, indexes, input_quantity)
        elif src.tags().get("YZPT_QUANTITY") in (
            "radiance",
            "toa_reflectance",
            "surface_reflectance",
        ):
            raise UserError("源影像已定标，请选择原始 DN", "quantity_mismatch")

        if method == "dos1":
            percentile = params.get("dark_percentile", 0.01)
            target = params.get("dark_reflectance", 0.01)
            for i, band in enumerate(indexes):
                raw_dark = _dark_value(
                    src,
                    band,
                    alpha,
                    percentile,
                    lambda f: progress(0.5 * (i + f) / len(indexes), "统计暗目标"),
                )
                dark = raw_dark * src.scales[band - 1] + src.offsets[band - 1]
                if not math.isfinite(dark) or dark > 1:
                    raise UserError(
                        f"第 {band} 波段暗目标超出反射率范围，请核对输入比例和物理量",
                        "invalid_toa_reflectance",
                    )
                coefficients[i].update(
                    dark_percentile=percentile,
                    dark_reflectance=target,
                    observed_dark=float(dark),
                    path_reflectance=max(0.0, dark - target),
                    zero_haze=bool(dark <= target),
                )

        profile = dict(
            driver="GTiff",
            width=src.width,
            height=src.height,
            count=len(indexes),
            dtype="float32",
            nodata=float("nan"),
            crs=src.crs,
            transform=src.transform,
            tiled=True,
            blockxsize=_TILE,
            blockysize=_TILE,
            compress="deflate",
            predictor=3,
            BIGTIFF="IF_SAFER",
        )
        staged = Path(folder) / "calibrated.tif"
        with rasterio.open(staged, "w", **profile) as dst:
            dst.update_tags(YZPT_QUANTITY=quantity, YZPT_CORRECTION=method)
            dst.colorinterp = tuple(src.colorinterp[b - 1] for b in indexes)
            count = math.ceil(src.width / _TILE) * math.ceil(src.height / _TILE)
            for i, (band, diag) in enumerate(zip(indexes, coefficients)):
                dst.set_band_description(i + 1, src.descriptions[band - 1] or f"Band {band}")
                dst.set_band_unit(i + 1, unit)
                dst.update_tags(i + 1, **diag)
                diag.update(
                    source_band=band,
                    valid_pixels=0,
                    below_zero=0,
                    above_one=0,
                    invalid_result_pixels=0,
                )
                if atmospheric:
                    diag.update(
                        source_scale=src.scales[band - 1], source_offset=src.offsets[band - 1]
                    )
                if method == "empirical_line":
                    diag["extrapolated_pixels"] = 0
                for j, window in enumerate(_windows(src)):
                    data = _read(src, band, window, alpha)
                    input_count = int(np.isfinite(data).sum())
                    if method == "empirical_line":
                        diag["extrapolated_pixels"] += int(
                            np.count_nonzero(
                                (data < diag["min_panel_dn"]) | (data > diag["max_panel_dn"])
                            )
                        )
                    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                        if atmospheric:
                            data = data * diag["source_scale"] + diag["source_offset"]
                        if method == "dos1":
                            data -= diag["path_reflectance"]
                        elif method == "sixs_coefficients":
                            y = diag["xa"] * data - diag["xb"]
                            denominator = 1 + diag["xc"] * y
                            data = np.divide(
                                y,
                                denominator,
                                out=np.full_like(y, np.nan),
                                where=denominator > 1e-12,
                            )
                        else:
                            data = data * diag["gain"] + diag["offset"]
                        data = data.astype("float32")
                    valid = np.isfinite(data)
                    valid_count = int(valid.sum())
                    data[~valid] = np.nan
                    diag["valid_pixels"] += valid_count
                    diag["invalid_result_pixels"] += input_count - valid_count
                    diag["below_zero"] += int(np.count_nonzero(data < 0))
                    if quantity != "radiance":
                        diag["above_one"] += int(np.count_nonzero(data > 1))
                    dst.write(data, i + 1, window=window)
                    fraction = (i + (j + 1) / count) / len(indexes)
                    progress((1 + fraction) / 2 if method == "dos1" else fraction, "写入校正影像")
                if not diag["valid_pixels"]:
                    raise UserError(f"第 {band} 波段没有有效校正结果", "empty_correction_band")
        staged.replace(output)
    return dict(
        method=method,
        input_quantity=input_quantity,
        output_quantity=quantity,
        unit=unit,
        bands=coefficients,
    )
