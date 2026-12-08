from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin

from app.core import UserError
from app.preprocess.radiometry import correct


def _write(path: Path, values: np.ndarray, **opts):
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        count=len(values),
        width=values.shape[2],
        height=values.shape[1],
        dtype=values.dtype,
        crs="EPSG:32650",
        transform=from_origin(430000, 3300000, 0.5, 0.5),
        **opts,
    ) as dst:
        dst.write(values)
        for band in dst.indexes:
            dst.set_band_description(band, f"波段 {band}")


def _run(path: Path, params: dict):
    output = path.with_stem(path.stem + "-输出")
    progress = []
    diag = correct(path, output, params, lambda f, message: progress.append(f))
    assert progress[-1] == 1
    assert progress == sorted(progress)
    return output, diag


def test_coefficient_calibration_mask_scale_and_second_stage(tmp_path):
    path = tmp_path / "试验 地块.tif"
    _write(path, np.array([[[0, 20, 85, 255]], [[0, 30, 80, 255]]], dtype="uint8"), nodata=255)
    with rasterio.open(path, "r+") as src:
        # Explicit gains apply to stored DN, ignoring a pre-existing scale.
        src.scales = (2, 3)
    output, diag = _run(
        path,
        dict(
            tool="radiometric",
            method="gain_offset",
            gains=[0.01, 0.02],
            offsets=[0.02, 0.1],
            output_quantity="toa_reflectance",
        ),
    )
    assert diag["input_quantity"] == "digital_number"
    assert diag["bands"][1]["above_one"] == 1
    with rasterio.open(output) as dst:
        np.testing.assert_allclose(dst.read(1)[0], [0.02, 0.22, 0.87, np.nan], rtol=1e-6)
        np.testing.assert_allclose(dst.read(2)[0], [0.1, 0.7, 1.7, np.nan], rtol=1e-6)
        assert dst.read(1, masked=True).mask.tolist() == [[False, False, False, True]]
        assert dst.scales == (1, 1)
        assert dst.units == ("1", "1")
        assert dst.crs.to_epsg() == 32650
        assert dst.descriptions == ("波段 1", "波段 2")
        assert dst.tags()["YZPT_QUANTITY"] == "toa_reflectance"

    corrected, details = _run(
        output, dict(tool="atmospheric", method="dos1", input_quantity="toa_reflectance")
    )
    assert details["bands"][0]["path_reflectance"] == pytest.approx(0.01)
    with rasterio.open(corrected) as dst:
        np.testing.assert_allclose(dst.read(2)[0], [0.01, 0.61, 1.61, np.nan], rtol=1e-6)
    with pytest.raises(UserError, match="物理量"):
        _run(corrected, dict(tool="atmospheric", method="dos1", input_quantity="toa_reflectance"))


def test_empirical_line_residuals_extrapolation_and_alpha(tmp_path):
    source = tmp_path / "标定板.tif"
    rgba = np.array(
        [[[2, 12, 22, 32]], [[4, 24, 44, 64]], [[8, 48, 88, 128]], [[255, 255, 0, 255]]],
        dtype="uint8",
    )
    _write(source, rgba, photometric="RGB")
    with rasterio.open(source, "r+") as src:
        src.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
    panels = [
        dict(dn=[x, 2 * x, 4 * x], reflectance=[rho, rho, rho])
        for x, rho in [(2, 0.1), (12, 0.5), (22, 0.9)]
    ]
    output, diag = _run(source, dict(tool="radiometric", method="empirical_line", panels=panels))
    with rasterio.open(output) as dst:
        assert dst.count == 3
        for b in dst.indexes:
            np.testing.assert_allclose(dst.read(b)[0], [0.1, 0.5, np.nan, 1.3])
    assert diag["bands"][2]["gain"] == pytest.approx(0.01)
    for band in diag["bands"]:
        assert band["fit_rmse"] < 1e-12
        assert band["valid_pixels"] == 3
        assert band["extrapolated_pixels"] == 1
        assert band["above_one"] == 1
    panels[0]["dn"] = panels[1]["dn"] = panels[2]["dn"]
    with pytest.raises(UserError, match="缺少差异"):
        _run(source, dict(tool="radiometric", method="empirical_line", panels=panels))


@pytest.mark.parametrize("dtype", ["int16", "float32", "float64", "uint32"])
def test_exact_dark_rank_across_tiles_with_scale_offset(tmp_path, dtype):
    path = tmp_path / "分块.tif"
    rng = np.random.default_rng(1267)
    raw = rng.integers(2000, 3200, size=(1, 520, 650)).astype(dtype)
    if dtype.startswith("float"):
        raw += rng.uniform(size=raw.shape).astype(dtype)
    if not dtype.startswith("uint"):
        raw -= 2517
    raw[:, 100:270, 5:16] = 8000
    _write(path, raw, nodata=8000)
    with rasterio.open(path, "r+") as src:
        src.scales = (1e-4,)
        src.offsets = (0.2,)
    output, diag = _run(
        path,
        dict(
            tool="atmospheric",
            method="dos1",
            input_quantity="toa_reflectance",
            dark_percentile=0.37,
            dark_reflectance=0.01,
        ),
    )
    valid = raw[raw != 8000].astype(float) * 1e-4 + 0.2
    expected = np.percentile(valid, 0.37, method="inverted_cdf")
    assert diag["bands"][0]["observed_dark"] == pytest.approx(expected, abs=1e-13)
    with rasterio.open(output) as dst:
        np.testing.assert_allclose(
            dst.read(1, masked=True).compressed(), valid - expected + 0.01, atol=1e-8
        )


def test_dos_preserves_valid_zero_negative_and_rejects_unscaled_dn(tmp_path):
    path = tmp_path / "低反射率.tif"
    _write(path, np.array([[[-0.005, 0.0, 0.6, np.inf, np.nan]]], dtype="float32"))
    result, diag = _run(
        path, dict(tool="atmospheric", method="dos1", input_quantity="toa_reflectance")
    )
    assert diag["bands"][0]["zero_haze"]
    assert diag["bands"][0]["below_zero"] == 1
    with rasterio.open(result) as dst:
        np.testing.assert_allclose(dst.read(1)[0], [-0.005, 0, 0.6, np.nan, np.nan])
    _write(path, np.array([[[125, 250]]], dtype="uint8"))
    with pytest.raises(UserError, match="反射率范围"):
        _run(path, dict(tool="atmospheric", method="dos1", input_quantity="toa_reflectance"))


def test_sixs_published_coefficient_example_and_singularity(tmp_path):
    # Rounded coefficients printed by 6S, as reproduced by Py6S author R. Wilson.
    path = tmp_path / "高分 辐亮度.tif"
    _write(path, np.array([[[38529, 40000]]], dtype="uint16"))
    with rasterio.open(path, "r+") as src:
        src.scales = (0.001,)
    params = dict(
        tool="atmospheric",
        method="sixs_coefficients",
        input_quantity="radiance",
        xa=[0.00685],
        xb=[0.03885],
        xc=[0.06835],
    )
    output, diag = _run(path, params)
    y = 0.00685 * 38.529 - 0.03885
    with rasterio.open(output) as dst:
        assert dst.read(1)[0, 0] == pytest.approx(y / (1 + 0.06835 * y))
    assert diag["bands"][0]["source_scale"] == 0.001
    _write(path, np.array([[[0.0, 2.0]]], dtype="float32"))
    output, diag = _run(path, params | dict(xa=[1.0], xb=[2.0], xc=[0.5]))
    assert diag["bands"][0]["invalid_result_pixels"] == 1
    with rasterio.open(output) as dst:
        np.testing.assert_allclose(dst.read(1)[0], [np.nan, 0.0])


def test_invalid_calibration_coefficient_and_all_nodata(tmp_path):
    path = tmp_path / "空栅格.tif"
    _write(path, np.full((2, 4, 9), 777, dtype="int16"), nodata=777)
    params = dict(
        tool="radiometric",
        method="gain_offset",
        gains=[0.2],
        offsets=[0],
        output_quantity="radiance",
    )
    with pytest.raises(UserError, match="共 2 个"):
        _run(path, params)
    with rasterio.open(path, "r+") as src:
        src.scales = (0.0001, 0.0001)
    with pytest.raises(UserError, match="有效暗目标样本"):
        _run(path, dict(tool="atmospheric", method="dos1", input_quantity="toa_reflectance"))


@pytest.mark.parametrize("unit", ["m", "K", "W/(m²·sr·nm)", "mW cm-2 sr-1 um-1"])
def test_incompatible_physical_units_are_not_calibration_inputs(unit):
    from app.preprocess.radiometry import supported_inputs

    assert supported_inputs(None, None, [unit]) == []


@pytest.mark.parametrize(
    "role,explicit_unit,allowed",
    [
        ("rgb", None, True),
        ("dsm", None, False),
        ("rgb", "cm", False),
    ],
)
def test_compound_vertical_units_do_not_masquerade_as_image_band_units(
    client, observation, role, explicit_unit, allowed
):
    from test_presentation import compound_wkt

    from app.preprocess.kernel import declared_band_units
    from app.preprocess.spatial_corrections import spatial_correction

    workspace = client.app.state.workspace
    path = workspace.require() / "rasters" / "复合坐标系.tif"
    count = 1 if role == "dsm" else 3
    grid = from_origin(500000, 3300000, 0.1, 0.1)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=16,
        height=16,
        count=count,
        dtype="uint8",
        crs=compound_wkt(),
        transform=grid,
    ) as dst:
        dst.write(np.full((count, 16, 16), 51, dtype="uint8"))
        if explicit_unit:
            dst.set_band_unit(1, explicit_unit)
    with rasterio.open(path) as original:
        assert original.units[-1] == "metre"
    obs = observation["observation"]["id"]
    item = workspace.add(
        "dataset",
        {
            "kind": "raster",
            "name": role,
            "path_rel": "rasters/复合坐标系.tif",
            "meta": {"data_role": role},
        },
        obs,
    )
    header = client.get(f"/api/v1/datasets/{item['id']}/calibration-header")
    assert header.is_success, header.text
    assert header.json()["bands"][0]["unit"] == explicit_unit
    assert ("digital_number" in header.json()["supported_inputs"]) == allowed

    params = dict(
        tool="radiometric",
        method="gain_offset",
        gains=[0.01] * count,
        offsets=[0.0] * count,
        output_quantity="toa_reflectance",
    )
    res = client.post(
        "/api/v1/jobs",
        json={
            "type": "preprocess",
            "params": params | dict(observation_id=obs, inputs=[{"dataset_id": item["id"]}]),
        },
    )
    assert res.is_success == allowed, res.text
    if allowed:
        from conftest import wait_job

        job = wait_job(client, res.json()["id"])
        assert job["state"] == "succeeded", job
        with rasterio.open(workspace.require() / job["result"]["datasets"][0]["path_rel"]) as out:
            assert declared_band_units(out) == ("1",) * count
            np.testing.assert_allclose(out.read(), 0.51)
    else:
        with pytest.raises(UserError, match="物理量"):
            _run(path, params | {"_source_metadata": {"data_role": role}})

    # Verify the warp onto a horizontal-only CRS does not serialize fallback metre as a band unit.
    points = []
    for i, pixel in enumerate(((0, 0), (15, 0), (0, 15))):
        x, y = grid @ pixel
        points.append(dict(id=str(i), src_x=x, src_y=y, dst_x=x, dst_y=y))
    aligned = path.with_stem("二维 输出")
    spatial_correction(
        [path],
        aligned,
        dict(tool="geometric", crs="EPSG:32650", points=points, inputs=[{}]),
        lambda *_: None,
    )
    with rasterio.open(aligned) as out:
        assert out.crs.to_epsg() == 32650
        assert declared_band_units(out)[0] == explicit_unit
