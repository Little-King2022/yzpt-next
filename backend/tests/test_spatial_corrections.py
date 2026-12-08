from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine
from rasterio.transform import from_origin

from app.core import UserError
from app.preprocess.spatial_corrections import spatial_correction


def image(path, data, transform, *, crs="EPSG:32650", nodata=None, mask=None):
    values = np.asarray(data, dtype="int16")
    if values.ndim == 2:
        values = values[np.newaxis, ...]
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        count=len(values),
        width=values.shape[2],
        height=values.shape[1],
        dtype=values.dtype,
        crs=crs,
        transform=transform,
        nodata=nodata,
    ) as dest:
        dest.write(values)
        dest.set_band_description(1, "Red edge")
        dest.set_band_unit(1, "reflectance")
        dest.scales = tuple(0.001 for _ in values)
        if mask is not None:
            dest.write_mask(mask)
    return path


def pairs(source, corrected, pixels):
    result = []
    for index, pixel in enumerate(pixels, 1):
        x, y = source @ pixel
        tx, ty = corrected @ pixel
        result.append(dict(id=str(index), src_x=x, src_y=y, dst_x=tx, dst_y=ty))
    return result


def run(paths, output, points, progress=lambda *_: None, **options):
    tool = "registration" if len(paths) > 1 else "geometric"
    params = dict(tool=tool, points=points, inputs=[{} for _ in paths], crs="EPSG:32650")
    return spatial_correction(paths, output, params | options, progress)


def test_registration_exact_rotated_reference_preserves_zero_mask_and_scales(tmp_path: Path):
    data = np.arange(35).reshape(5, 7)
    mask = np.full(data.shape, 255, np.uint8)
    mask[2, 3] = 0
    src_transform = Affine(0.0001, -0.00002, 117.6, 0.00003, -0.00008, 31.8)
    target = Affine(1.4, 0.2, 490000, -0.1, -2.5, 3400000)
    src = image(tmp_path / "无人机影像.tif", data, src_transform, crs="EPSG:4326", mask=mask)
    ref = image(tmp_path / "另一期.tif", np.full((8, 10), 22), target)
    # Place the first source cell at reference column 2, row 1.
    corrected = target @ Affine.translation(2, 1)
    points = pairs(src_transform, corrected, [(0.5, 0.5), (6.5, 0.5), (0.5, 4.5), (6.5, 4.5)])
    dst = tmp_path / "已配准.tif"
    result = run([src, ref], dst, points)
    assert result["rmse_pixels"] < 1e-7
    assert result["point_count"] == 4 and result["degrees_of_freedom"] == 2
    assert result["source_crs"] == "EPSG:4326" and result["target_crs"] == "EPSG:32650"
    assert result["pixel_to_target_gdal"] == pytest.approx(corrected.to_gdal())
    assert result["residual_unit"] == "metre"
    with rasterio.open(dst) as out:
        assert out.transform == target
        assert out.shape == (8, 10)
        assert out.count == 1 and out.units[0] == "reflectance"
        assert out.scales == (0.001,) and out.descriptions == ("Red edge",)
        values = out.read(1, masked=True)
        assert values[1, 2] == 0 and not values.mask[1, 2]
        assert values.mask[3, 5] and values.mask[0, 0] and values.mask[-1, -1]
        np.testing.assert_array_equal(values[1:6, 2:9].compressed(), data[mask != 0])


def test_geometric_covers_sheared_footprint_and_samples_inverse_transform(tmp_path: Path):
    raw = np.arange(48).reshape(6, 8)
    origin = from_origin(500000, 3300000, 2, 2)
    corrected = Affine(2, 0.5, 499999, 0.25, -2, 3300001)
    src = image(tmp_path / "源.tif", raw, origin, nodata=-999)
    points = pairs(origin, corrected, [(0.5, 0.5), (7.5, 0.5), (3.5, 5.5)])
    dst = tmp_path / "几何校正.tif"
    result = run([src], dst, points, resolution=1)
    assert result["degrees_of_freedom"] == 0
    with rasterio.open(dst) as out:
        assert out.shape == (14, 19) and out.res == (1, 1)
        assert out.bounds == pytest.approx((499999, 3299989, 500018, 3300003))
        values = out.read(1, masked=True)
        for row in range(out.height):
            for col in range(out.width):
                sx, sy = ~corrected @ out.xy(row, col)
                # A center on a source cell edge may round to either neighbour.
                if min(abs(sx - round(sx)), abs(sy - round(sy))) < 1e-7:
                    continue
                if 0 <= sx < 8 and 0 <= sy < 6:
                    assert values[row, col] == raw[int(sy), int(sx)]
                else:
                    assert values.mask[row, col]


def test_overdetermined_fit_reports_expected_world_and_pixel_residuals(tmp_path):
    transform = from_origin(340000, 4500000, 2, 2)
    src = image(tmp_path / "原始.tif", np.ones((20, 20)), transform)
    points = pairs(transform, transform, [(3, 3), (14, 3), (3, 14), (14, 14)])
    for point, perturbation in zip(points, [0.5, -0.5, -0.5, 0.5], strict=True):
        point["dst_x"] += perturbation
    result = run([src], tmp_path / "输出.tif", points)
    assert result["rmse"] == pytest.approx(0.5)
    assert result["rmse_pixels"] == pytest.approx(0.25)
    assert [p["dx"] for p in result["residuals"]] == pytest.approx([-0.5, 0.5, 0.5, -0.5])
    assert result["control_hull_fraction"] == pytest.approx(121 / 400)


def test_separate_nodata_in_multiband_warp(tmp_path):
    transform = from_origin(100, 200, 1, 1)
    values = np.array([[[0, 10, 10], [0, 10, 10]], [[200, 100, 100], [200, 100, 100]]])
    src = image(tmp_path / "多波段.tif", values, transform, nodata=0)
    ref = image(tmp_path / "目标.tif", np.ones((2, 3)), transform @ Affine.translation(0.5, 0))
    points = pairs(transform, transform, [(0.5, 0.5), (2.5, 0.5), (1.5, 1.5)])
    run([src, ref], tmp_path / "输出.tif", points, resampling="bilinear")
    with rasterio.open(tmp_path / "输出.tif") as out:
        assert out.read(1)[0, 0] == 10
        assert out.read(2)[0, 0] == 150


@pytest.mark.parametrize(
    ("pixels", "expected"),
    [
        ([(0, 1), (1, 1), (2, 1)], "degenerate_control_points"),
        ([(0, 1), (0, 1), (2, 2)], "invalid_control_points"),
        ([(0, 1), (2, 1), (2, 6)], "control_point_outside"),
    ],
)
def test_invalid_control_points_do_not_write(tmp_path, pixels, expected):
    origin = from_origin(1, 10, 1, 1)
    src = image(tmp_path / "源.tif", np.zeros((5, 5)), origin)
    dst = tmp_path / "输出.tif"
    with pytest.raises(UserError) as exc:
        run([src], dst, pairs(origin, origin, pixels))
    assert exc.value.code == expected
    assert not dst.exists()


def test_source_mask_overrides_numeric_sentinel_and_preserves_valid_zero(tmp_path):
    transform = from_origin(100, 200, 1, 1)
    values = np.arange(25).reshape(5, 5)
    mask = np.full((5, 5), 255, np.uint8)
    mask[1, 2] = 0
    src = image(tmp_path / "零值.tif", values, transform, nodata=0, mask=mask)
    with rasterio.open(src, "r+") as source:
        source.update_tags(YZPT_QUANTITY="toa_reflectance")
    points = pairs(transform, transform, [(0, 0), (5, 0), (0, 5)])
    dst = tmp_path / "校正.tif"
    run([src], dst, points)
    with rasterio.open(dst) as out:
        np.testing.assert_array_equal(out.read_masks(1), mask)
        assert out.read(1)[0, 0] == 0
        assert out.tags()["YZPT_QUANTITY"] == "toa_reflectance"


def test_reference_overlap_and_resolution_checks_before_writing(tmp_path):
    origin = from_origin(500000, 3300000, 1, 1)
    src = image(tmp_path / "源.tif", np.ones((16, 16)), origin)
    ref = image(tmp_path / "参考.tif", np.ones((32, 32)), from_origin(200000, 2000000, 1, 1))
    points = pairs(origin, origin, [(1, 1), (15, 1), (1, 15)])
    dst = tmp_path / "输出.tif"
    for paths, code, options in [
        ([src, ref], "empty_registration", {}),
        ([src], "resolution_too_fine", {"resolution": 0.01}),
    ]:
        with pytest.raises(UserError) as exc:
            run(paths, dst, points, **options)
        assert exc.value.code == code
        assert not dst.exists()


def test_cancel_at_tile_boundary_then_retry(tmp_path):
    origin = from_origin(500000, 3300000, 1, 1)
    src = image(tmp_path / "源.tif", np.ones((300, 300)), origin)
    dst = tmp_path / "结果.tif"
    points = pairs(origin, origin, [(0, 0), (300, 0), (0, 300)])

    def cancel(value, _):
        if value > 0:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        run([src], dst, points, progress=cancel)
    assert not dst.exists()
    run([src], dst, points)
    with rasterio.open(dst) as out:
        assert out.shape == (300, 300) and out.read(1).min() == 1
