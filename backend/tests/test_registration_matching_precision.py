from pathlib import Path

import cv2
import numpy as np
import rasterio
from affine import Affine
from rasterio.transform import from_origin

from app.preprocess.registration_matching import match_points
from app.preprocess.spatial_corrections import spatial_correction


def _image() -> np.ndarray:
    rng = np.random.default_rng(2027)
    noise = rng.uniform(0, 255, size=(700, 760)).astype(np.float32)
    broad = cv2.GaussianBlur(noise, (0, 0), 8)
    fine = cv2.GaussianBlur(noise, (0, 0), 1.4)
    return np.clip(128 + (broad - 127) * 8 + (fine - 127) * 3, 1, 255).astype(np.uint8)


def _write(file: Path, pixels: np.ndarray, transform: Affine) -> None:
    with rasterio.open(
        file,
        "w",
        driver="GTiff",
        width=pixels.shape[1],
        height=pixels.shape[0],
        count=1,
        dtype=pixels.dtype,
        crs="EPSG:32650",
        transform=transform,
        nodata=0,
    ) as dst:
        dst.write(pixels, 1)


def test_measured_ties_recover_shifted_integer_crop_pixel_for_pixel(tmp_path):
    ref_image = _image()
    source, reference = tmp_path / "裁片.tif", tmp_path / "完整参考.tif"
    grid = from_origin(440000, 3300000, 2, 2)
    _write(reference, ref_image, grid)
    crop = ref_image[55:595, 128:693]
    _write(source, crop, grid @ Affine.translation(145, 78))
    points, info = match_points([source, reference], lambda *_: None)
    assert info["subpixel_refined_points"] >= 12
    out = tmp_path / "配准.tif"
    spatial_correction(
        [source, reference],
        out,
        dict(tool="registration", points=points, inputs=[{}, {}], resampling="nearest"),
        lambda *_: None,
    )
    with rasterio.open(out) as reg:
        result = reg.read(1)
        assert reg.transform == grid
        assert np.array_equal(result[55:595, 128:693], crop)
        assert np.count_nonzero(result) == crop.size


def test_ties_measure_subpixel_affine_with_rotation_scale_and_exposure_change(tmp_path):
    moving = _image()
    affine = cv2.getRotationMatrix2D((380, 350), 6.5, 0.92)
    affine[:, 2] += [9.32, -7.45]
    reference = cv2.warpAffine(moving, affine, (760, 700), flags=cv2.INTER_LINEAR)
    reference = np.where(reference > 0, reference * 0.61 + 25, 0).astype("uint8")
    # Deliberately identical map headers. Registration must recover the image displacement.
    grid = from_origin(440000, 3300000, 2, 2)
    paths = [tmp_path / "源.tif", tmp_path / "参考.tif"]
    for path, data in zip(paths, [moving, reference]):
        _write(path, data, grid)
    points, info = match_points(paths, lambda *_: None)
    assert info["subpixel_refined_points"] >= 12
    measured_src = np.array([(~grid) @ (p["src_x"], p["src_y"]) for p in points]) - 0.5
    measured_dst = np.array([(~grid) @ (p["dst_x"], p["dst_y"]) for p in points]) - 0.5
    design = np.column_stack((measured_src, np.ones(len(points))))
    fitted = np.linalg.lstsq(design, measured_dst, rcond=None)[0]
    independent = np.array(
        [[100, 100, 1], [650, 100, 1], [600, 590, 1], [90, 580, 1], [313, 333, 1]]
    )
    assert np.linalg.norm(independent @ (fitted - affine.T), axis=1).max() < 0.25
