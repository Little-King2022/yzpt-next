from __future__ import annotations

import json

import numpy as np
import pytest

from app.core import UserError
from app.pointcloud import run
from app.pointcloud.kernel import extract_leaves, transverse_widths
from app.pointcloud.loading import load_points
from app.pointcloud.schemas import PointCloudRequest, PointCloudResult
from app.services.pointcloud import inspect_pointcloud, prepare_pointcloud, publish_pointcloud


def request(**values) -> PointCloudRequest:
    return PointCloudRequest(observation_id="o", dataset_id="d", coordinate_unit="mm",
                             contraction_iterations=0, neighbors=8, connection_radius_mm=5,
                             cluster_eps_mm=10, voxel_size_mm=0.5, **values)


def leaf_surface(offset=0):
    distance, width = np.meshgrid(np.linspace(0, 0.04, 81), np.linspace(-0.003, 0.003, 7))
    return np.column_stack((distance.ravel() + offset, width.ravel(), distance.ravel()))


def test_unlimited_candidates_and_explicit_angle_definition():
    points = np.vstack([leaf_surface(index) for index in range(4)])
    leaves, diagnostics = extract_leaves(points, request())
    assert len(leaves) == 4
    assert diagnostics["graph_component_count"] == 4
    assert all(leaf.angle_vertical_deg == pytest.approx(45, abs=2) for leaf in leaves)
    assert all(leaf.length_arc_mm >= leaf.length_straight_mm - 1e-8 for leaf in leaves)
    assert all(leaf.length_straight_mm == pytest.approx(np.sqrt(2) * 40, abs=1) for leaf in leaves)
    limited, diagnostics = extract_leaves(points, request(max_leaves=2))
    assert len(limited) == 2 and diagnostics["truncated_candidates"] == 2


def test_width_is_transverse_and_rotation_invariant():
    x, y = np.meshgrid(np.linspace(0, 0.1, 201), np.linspace(-0.005, 0.005, 21))
    points = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
    curve = np.column_stack((np.linspace(0, 0.1, 50), np.zeros(50), np.zeros(50)))
    widths = transverse_widths(points, curve, 0.015)
    assert np.mean(widths) == pytest.approx(9, abs=0.3)
    angle = np.pi / 4
    rotation = np.array([[np.cos(angle), -np.sin(angle), 0],
                         [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    rotated = transverse_widths(points @ rotation.T, curve @ rotation.T, 0.015)
    assert np.mean(rotated) == pytest.approx(np.mean(widths), abs=0.1)


def test_text_units_bounded_sampling_roi_and_malformed_input(tmp_path):
    path = tmp_path / "中文 点云.txt"
    points = leaf_surface() * 1000
    np.savetxt(path, points)
    mm, metadata = load_points(path, request(target_points=100))
    np.savetxt(path, points / 1000)
    meters, meter_metadata = load_points(path, request().model_copy(update={
        "coordinate_unit": "m", "target_points": 100}))
    np.testing.assert_allclose(mm, meters, atol=1e-10)
    assert len(mm) <= 100 and metadata["reservoir_sampled"]
    assert metadata["source_point_count"] == len(points)
    assert meter_metadata["scale_to_m"] == 1
    path.write_text("0 0 0\nwrong data\n", "utf-8")
    with pytest.raises(UserError) as error:
        load_points(path, request())
    assert error.value.code == "invalid_pointcloud"


def test_sparse_or_empty_cloud_is_error_instead_of_zero(tmp_path):
    path = tmp_path / "空点云.xyz"
    path.write_text("0 0 0\n1 1 1\n", "utf-8")
    with pytest.raises(UserError) as error:
        load_points(path, request())
    assert error.value.code == "pointcloud_insufficient_points"
    points = np.column_stack((np.arange(100), np.zeros(100), np.arange(100)))
    with pytest.raises(UserError) as error:
        extract_leaves(points, request())
    assert error.value.code == "pointcloud_no_leaf_candidates"


def test_las_crs_unit_mismatch_and_reading(tmp_path):
    import laspy
    from pyproj import CRS

    path = tmp_path / "真实格式 中文.las"
    cloud = laspy.create(point_format=3, file_version="1.2")
    cloud.header.scales = [0.00001] * 3
    cloud.header.offsets = [500000, 3300000, 0]
    cloud.header.add_crs(CRS.from_epsg(32650))
    source = leaf_surface()
    cloud.x, cloud.y, cloud.z = source[:, 0] + 500000, source[:, 1] + 3300000, source[:, 2]
    cloud.write(path)
    with pytest.raises(UserError) as error:
        load_points(path, request())
    assert error.value.code == "pointcloud_unit_mismatch"
    points, metadata = load_points(path, request().model_copy(update={"coordinate_unit": "m"}))
    assert len(points) > 100
    assert metadata["source_crs"] == "EPSG:32650"


def test_compute_publish_evidence_and_source_revision(client, observation):
    workspace = client.app.state.workspace
    path = workspace.require() / "pointclouds" / "中文 单株.txt"
    np.savetxt(path, leaf_surface() * 1000)
    dataset = workspace.add("dataset", {"kind": "pointcloud", "name": "单株点云",
        "path_rel": path.relative_to(workspace.require()).as_posix()}, observation["observation"]["id"])
    body = request().model_copy(update={"observation_id": observation["observation"]["id"],
                                       "dataset_id": dataset["id"]})
    params = prepare_pointcloud(workspace, body) | {"_job_id": "pointcloud-test"}
    before = path.read_bytes()
    payload = run(workspace.require(), params, lambda *_: None)
    result = PointCloudResult.model_validate(payload["pointcloud_result"])
    assert result.leaf_count == 1 and result.coordinate_unit == "mm"
    assert result.scale_to_m == 0.001 and result.input_sha256
    assert payload["measurements"] == []  # No fabricated plot association.
    assert path.read_bytes() == before
    for temporary, final in payload["staged"].items():
        destination = workspace.require() / final
        destination.parent.mkdir(parents=True, exist_ok=True)
        (workspace.require() / temporary).replace(destination)
    with workspace.session() as session:
        publish_pointcloud(workspace, session, "pointcloud-test", {}, payload)
    assert workspace.get("pointcloud_result", result.id)["data"]["leaf_count"] == 1
    curves = json.loads((workspace.require() / result.files[-1]).read_text("utf-8"))
    assert curves["coordinate_unit"] == "mm"
    assert len(curves["features"][0]["geometry"]["coordinates"]) == 50
    path.write_text("changed", "utf-8")
    with pytest.raises(UserError) as error:
        run(workspace.require(), params, lambda *_: None)
    assert error.value.code == "input_changed"


def test_inspection_is_bounded_and_native_plot_association_requires_confirmation(client, observation):
    from test_phenotyping import feature

    workspace = client.app.state.workspace
    path = workspace.require() / "pointclouds" / "采样点云.txt"
    np.savetxt(path, np.tile(leaf_surface() * 1000, (30, 1)))
    oid = observation["observation"]["id"]
    dataset = workspace.add("dataset", {"kind": "pointcloud", "name": "点云",
        "path_rel": path.relative_to(workspace.require()).as_posix()}, oid)
    view = inspect_pointcloud(workspace, dataset["id"])
    assert view.sample_only and view.sample_point_count == 10000
    assert view.coordinate_unit is None and view.point_count is None
    item = feature()
    item.pop("id")
    saved = client.post("/api/v1/plots:batch", json={"type": "FeatureCollection", "features": [item],
        "crs": "EPSG:32650", "revision": 0, "observation_id": oid,
        "field_id": observation["field"]["id"]}).json()
    body = request().model_copy(update={"observation_id": oid, "dataset_id": dataset["id"],
        "plot_id": saved["features"][0]["id"]})
    with pytest.raises(UserError) as error:
        prepare_pointcloud(workspace, body)
    assert error.value.code == "pointcloud_association_confirmation_required"
    body = body.model_copy(update={"association_source": "user_confirmed"})
    params = prepare_pointcloud(workspace, body)
    assert params["_plot"]["association"] == "user_confirmed_unverified"


def test_las_plot_association_crops_actual_points_and_rejects_non_overlap(client, observation):
    import laspy
    from pyproj import CRS
    from test_phenotyping import feature

    workspace = client.app.state.workspace
    path = workspace.require() / "pointclouds" / "地理点云.las"
    cloud = laspy.create(point_format=3, file_version="1.2")
    cloud.header.scales, cloud.header.offsets = [0.00001] * 3, [500000, 3300000, 0]
    cloud.header.add_crs(CRS.from_epsg(32650))
    source = leaf_surface()
    cloud.x, cloud.y, cloud.z = source[:, 0] + 500000, source[:, 1] + 3300000, source[:, 2]
    cloud.write(path)
    oid = observation["observation"]["id"]
    dataset = workspace.add("dataset", {"kind": "pointcloud", "name": "点云",
        "path_rel": path.relative_to(workspace.require()).as_posix()}, oid)
    metadata = inspect_pointcloud(workspace, dataset["id"])
    assert metadata.coordinate_unit == "m" and metadata.point_count == len(source)
    item = feature()
    item.pop("id")
    saved = client.post("/api/v1/plots:batch", json={"type": "FeatureCollection", "features": [item],
        "crs": "EPSG:32650", "revision": 0, "observation_id": oid,
        "field_id": observation["field"]["id"]}).json()
    body = request().model_copy(update={"coordinate_unit": "m", "observation_id": oid,
        "dataset_id": dataset["id"], "plot_id": saved["features"][0]["id"]})
    params = prepare_pointcloud(workspace, body)
    assert params["_plot"]["association"] == "spatially_cropped"
    _, detail = load_points(path, body, clip_geometry=params["_plot"]["clip_geometry"])
    assert 0 < detail["roi_point_count"] < len(source)
    cloud.x = np.asarray(cloud.x) + 1000
    cloud.write(path)
    with pytest.raises(UserError) as error:
        prepare_pointcloud(workspace, body)
    assert error.value.code == "pointcloud_plot_no_overlap"
