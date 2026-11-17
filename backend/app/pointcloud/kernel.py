from __future__ import annotations

from collections import Counter

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

from ..core import UserError
from .schemas import LeafCandidate, PointCloudRequest

METHOD_VERSION = "leaf-graph-2.0.0"


def contract(points: np.ndarray, request: PointCloudRequest, progress) -> np.ndarray:
    skeleton = points.copy()
    for iteration in range(request.contraction_iterations):
        # Preserve the legacy nearest-neighbor contraction instead of smoothing
        # whole neighborhoods, which can erase a short leaf after many iterations.
        _, indices = cKDTree(skeleton).query(skeleton, k=2)
        centers = skeleton[indices[:, 1:]].mean(axis=1)
        skeleton += request.contraction_factor * (centers - skeleton)
        progress(0.15 + (iteration + 1) / max(request.contraction_iterations, 1) * 0.2,
                 "收缩点云骨架")
    return skeleton


def growth_graph(points: np.ndarray, radius: float, neighbors: int) -> csr_matrix:
    distance, indices = cKDTree(points).query(points, k=min(neighbors + 1, len(points)),
                                             distance_upper_bound=radius)
    rows = np.repeat(np.arange(len(points)), distance.shape[1] - 1)
    columns, values = indices[:, 1:].ravel(), distance[:, 1:].ravel()
    usable = np.isfinite(values) & (columns < len(points))
    rows, columns, values = rows[usable], columns[usable], values[usable]
    # A directed graph makes the growth preference independent of insertion order.
    first = np.r_[rows, columns]
    second = np.r_[columns, rows]
    edges = np.unique(np.column_stack((first, second)), axis=0)
    if not len(edges):
        return csr_matrix((len(points), len(points)))
    distances = np.linalg.norm(points[edges[:, 1]] - points[edges[:, 0]], axis=1)
    dz = points[edges[:, 1], 2] - points[edges[:, 0], 2]
    weights = np.maximum(distances, 1e-9) * np.where(dz > 0, 0.7, np.where(dz < -0.002, 2, 1))
    return csr_matrix((weights, (edges[:, 0], edges[:, 1])), shape=(len(points), len(points)))


def cluster_tips(points: np.ndarray, ratio: float, eps: float) -> list[int]:
    candidates = np.argsort(-points[:, 2], kind="stable")[:max(2, int(np.ceil(len(points) * ratio)))]
    tree = cKDTree(points[candidates])
    neighborhoods = tree.query_ball_point(points[candidates], eps)
    labels = np.full(len(candidates), -1, dtype="int64")
    cluster = 0
    for index, adjacent in enumerate(neighborhoods):
        if labels[index] >= 0 or len(adjacent) < 2:
            continue
        stack = [index]
        labels[index] = cluster
        while stack:
            current = stack.pop()
            if len(neighborhoods[current]) < 2:
                continue
            for neighbor in neighborhoods[current]:
                if labels[neighbor] < 0:
                    labels[neighbor] = cluster
                    stack.append(neighbor)
        cluster += 1
    return [int(candidates[np.flatnonzero(labels == label)[0]]) for label in range(cluster)]


def smooth_path(points: np.ndarray, count: int = 50) -> np.ndarray:
    distance = np.r_[0, np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    distinct = np.r_[True, np.diff(distance) > 1e-12]
    points, distance = points[distinct], distance[distinct]
    if len(points) < 2 or distance[-1] <= 0:
        raise UserError("骨架路径退化，无法计算叶片长度", "pointcloud_degenerate_path")
    samples = np.linspace(0, distance[-1], count)
    return np.column_stack([np.interp(samples, distance, points[:, axis]) for axis in range(3)])


def transverse_widths(points: np.ndarray, curve: np.ndarray, radius: float) -> list[float]:
    tree = cKDTree(points)
    widths = []
    for index in range(5, len(curve) - 5, 4):
        tangent = curve[index + 1] - curve[index - 1]
        length = np.linalg.norm(tangent)
        if length < 1e-12:
            continue
        tangent /= length
        selected = tree.query_ball_point(curve[index], radius)
        if len(selected) < 5:
            continue
        offsets = points[selected] - curve[index]
        axial = offsets @ tangent
        offsets = offsets[np.abs(axial) <= radius / 3]
        if len(offsets) < 5:
            continue
        transverse = offsets - np.outer(offsets @ tangent, tangent)
        _, _, axes = np.linalg.svd(transverse - transverse.mean(axis=0), full_matrices=False)
        projected = transverse @ axes[0]
        width = float(np.quantile(projected, 0.95) - np.quantile(projected, 0.05))
        if width > 1e-9:
            widths.append(width * 1000)
    return widths


def extract_leaves(points: np.ndarray, request: PointCloudRequest, progress=lambda *_: None):
    skeleton = contract(points, request, progress)
    graph = growth_graph(skeleton, request.connection_radius_mm / 1000, request.neighbors)
    count, labels = connected_components(graph, directed=False)
    leaves = []
    diagnostics = {"graph_component_count": int(count), "discarded_components": 0,
                   "unreachable_tips": 0, "candidate_tip_count": 0, "truncated_candidates": 0}
    paths_by_component = []
    sizes = np.bincount(labels)
    retained_components = np.flatnonzero(sizes >= request.min_component_points)
    diagnostics["discarded_components"] = int(count - len(retained_components))
    for component in retained_components:
        members = np.flatnonzero(labels == component)
        local = skeleton[members]
        tips = members[cluster_tips(local, request.top_z_ratio, request.cluster_eps_mm / 1000)]
        diagnostics["candidate_tip_count"] += len(tips)
        root = int(members[np.argmin(local[:, 2])])
        distances, predecessors = dijkstra(graph, indices=root, return_predecessors=True)
        paths = []
        for tip in tips:
            if not np.isfinite(distances[tip]) or tip == root:
                diagnostics["unreachable_tips"] += 1
                continue
            path, current = [int(tip)], int(tip)
            while current != root:
                current = int(predecessors[current])
                if current < 0 or len(path) > len(points):
                    raise UserError("骨架路径无效", "pointcloud_invalid_path")
                path.append(current)
            paths.append(list(reversed(path)))
        paths_by_component.append((component, paths))
        progress(0.4 + (component + 1) / max(count, 1) * 0.35, "提取叶片候选")
    all_paths = [(component, path) for component, paths in paths_by_component for path in paths]
    all_paths.sort(key=lambda item: -skeleton[item[1][-1], 2])
    if request.max_leaves is not None and len(all_paths) > request.max_leaves:
        diagnostics["truncated_candidates"] = len(all_paths) - request.max_leaves
        all_paths = all_paths[:request.max_leaves]
    if len(all_paths) > 200:
        raise UserError("叶片候选超过200个，请缩小点云范围或调整聚类间距", "pointcloud_too_many_candidates")
    memberships = {component: Counter(node for path in paths for node in set(path))
                   for component, paths in paths_by_component}
    for component, path in all_paths:
        flags = ["candidate_leaf_unvalidated"]
        if len(path) < 3:
            continue
        shared = [index for index, node in enumerate(path[:-2]) if memberships[component][node] > 1]
        if shared:
            path = path[shared[-1]:]
        else:
            flags.append("stem_not_separated")
        curve = smooth_path(skeleton[path])
        arc = float(np.linalg.norm(np.diff(curve, axis=0), axis=1).sum() * 1000)
        chord = curve[-1] - curve[0]
        straight = float(np.linalg.norm(chord) * 1000)
        if straight <= 1e-6:
            continue
        angle = float(np.degrees(np.arccos(np.clip(abs(chord[2]) / np.linalg.norm(chord), 0, 1))))
        widths = transverse_widths(points, curve, request.width_radius_mm / 1000)
        if not widths:
            flags.append("width_unresolved")
        elif max(widths) > 1.8 * request.width_radius_mm:
            flags.append("width_search_radius_limited")
        leaves.append(LeafCandidate(
            id=f"leaf-{len(leaves) + 1}", component=component, length_arc_mm=arc,
            length_straight_mm=straight, width_mm=float(np.mean(widths)) if widths else None,
            angle_vertical_deg=angle, path=curve.tolist(), width_samples=widths, qc=flags,
        ))
    if not leaves:
        raise UserError("未提取到可测量叶片；请检查点间距、坐标单位、范围和聚类参数",
                        "pointcloud_no_leaf_candidates")
    return leaves, diagnostics
