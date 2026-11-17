"""Prepare a self-contained, read-only-derived scientific demo without invoking models.

Run with the managed backend Python. Existing outputs are never overwritten.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import time
import uuid
import zipfile
from collections import Counter
from contextlib import closing
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from pyproj import CRS, Transformer
from rasterio.enums import MaskFlags, Resampling
from rasterio.features import geometry_window
from rasterio.shutil import copy as raster_copy
from rasterio.warp import transform_bounds
from rasterio.windows import Window
from shapely import force_2d, transform
from shapely.geometry import mapping, shape

REFERENCE_KEYS = {"path_rel", "thumbnail_rel", "preview_rel", "source_path_rel", "manifest_ref", "script_ref"}
OMITTED_KEYS = {"credential_ref", "api_key", "access_token", "refresh_token", "password",
                "secret", "base_url", "provider_context_ref", "provider_context_path",
                "memory_settings", "instructions"}
EXCLUDED_PARTS = {"cache", "plots", "job-publication", ".agent-memory", ".agent-tools"}
ROOT_KINDS = {"trait_measurement", "algorithm_run", "analysis", "raster_regression",
              "pointcloud_result", "report", "phenotype_recipe"}
CREDENTIAL_KEYS = {"credential_ref", "api_key", "access_token", "refresh_token", "password",
                   "secret", "authorization", "base_url"}
SECRET = re.compile(r"(?:sk-proj-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{32,}|gh[pousr]_[A-Za-z0-9]{30,}|"
                    r"AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)")


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(8 * 1024 * 1024):
            value.update(block)
    return value.hexdigest()


def dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), "utf-8")


def permitted(relative: str) -> bool:
    parts = Path(relative.replace("\\", "/")).parts
    return bool(parts) and not any(part.casefold() in EXCLUDED_PARTS
                                  or part.casefold().startswith("provider-context") for part in parts)


def local_file(root: Path, relative: str) -> Path:
    candidate = root / relative
    if not relative or Path(relative).is_absolute() or not candidate.resolve().is_relative_to(root):
        raise ValueError(f"Reference escapes workspace: {relative}")
    if not permitted(relative) or candidate.is_symlink():
        raise ValueError(f"Private or transient reference: {relative}")
    return candidate


def paths(value, key=""):
    if isinstance(value, dict):
        for name, item in value.items():
            if name in REFERENCE_KEYS and isinstance(item, str) and item:
                yield item.replace("\\", "/")
            elif name == "files" and isinstance(item, list):
                yield from (entry.replace("\\", "/") for entry in item if isinstance(entry, str))
            else:
                yield from paths(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from paths(item, key)


def clean(value, source: Path, *, checkpoint=False):
    if isinstance(value, list):
        return [clean(item, source, checkpoint=checkpoint) for item in value
                if not (checkpoint and isinstance(item, dict) and item.get("part_kind") == "system-prompt")]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in OMITTED_KEYS or key in {"staged", "exports"}:
            continue
        if key == "model_snapshot":
            result[key] = {name: item[name] for name in ("provider", "model_id") if name in item}
        elif key == "provider_context_required":
            result[key] = False
        elif key == "external_path" and item:
            # A public artifact must use a local formal path, never an old host path.
            raise ValueError("An external artifact entered the curated selection")
        elif key in REFERENCE_KEYS and isinstance(item, str):
            normalized = item.replace("\\", "/")
            candidate = Path(item)
            if candidate.is_absolute():
                if not candidate.resolve().is_relative_to(source):
                    raise ValueError(f"Executable reference is outside source: {item}")
                normalized = candidate.resolve().relative_to(source).as_posix()
            if normalized and not permitted(normalized):
                continue
            if normalized.startswith("vectors/") and not (source / normalized).is_file():
                result["original_" + key] = normalized
                result["demo_original_source_unavailable"] = True
                continue
            result[key] = normalized
        elif key == "files" and isinstance(item, list):
            result[key] = [entry.replace("\\", "/") for entry in item
                           if isinstance(entry, str) and permitted(entry)
                           and not (entry.replace("\\", "/").startswith("vectors/")
                                    and not (source / entry).is_file())]
        elif key == "path" and isinstance(item, str) and Path(item).is_absolute():
            # Historic external request paths are provenance, not reusable inputs.
            result["original_source_path"] = item
        else:
            result[key] = clean(item, source, checkpoint=checkpoint)
    return result


def references(value, identifiers: set[str]):
    if isinstance(value, str) and value in identifiers:
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from references(item, identifiers)
    elif isinstance(value, list):
        for item in value:
            yield from references(item, identifiers)


def validate_private_content(root: Path) -> dict:
    """Names-only validation: never emit a matched value or a row's text."""
    findings = []
    json_fields = text_files = document_parts = 0

    def inspect(value, location, depth=0):
        if depth > 30:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                child = location + "/" + key
                if key.casefold() in CREDENTIAL_KEYS and item:
                    findings.append(child)
                inspect(item, child, depth + 1)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                inspect(item, location + f"/{index}", depth + 1)
        elif isinstance(value, str):
            if SECRET.search(value):
                findings.append(location + "/known_secret_pattern")
            if value[:1] in {"{", "["}:
                try:
                    inspect(json.loads(value), location + "/embedded_json", depth + 1)
                except (ValueError, RecursionError):
                    pass

    with closing(sqlite3.connect(root / "yzpt.db")) as db:
        for table in ("entity", "plot", "agent_run", "run_event", "agent_checkpoint", "control_request", "tool_effect"):
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")
                       if row[1] in {"data", "geom"}]
            for column in columns:
                for index, row in enumerate(db.execute(f"SELECT {column} FROM {table}")):
                    json_fields += 1
                    inspect(json.loads(row[0]), f"sqlite:{table}/{column}/{index}")
        sessions = db.execute("SELECT COUNT(*) FROM entity WHERE kind='agent_session'").fetchone()[0]
        unrelated = db.execute("SELECT COUNT(*) FROM agent_run WHERE json_extract(data,'$.observation_id') IS NULL").fetchone()[0]
        if unrelated:
            findings.append("sqlite:agent_run/unbound_history")
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if path.suffix in {".py", ".ps1", ".log"} or any(part.startswith("provider-context") for part in path.parts):
            findings.append(relative + "/native_or_provider_file")
        if path.suffix in {".json", ".jsonl", ".csv", ".txt", ".md", ".log", ".yaml", ".yml"}:
            text_files += 1
            text = path.read_text("utf-8-sig")
            if path.suffix == ".json":
                inspect(json.loads(text), "file:" + relative)
            elif SECRET.search(text):
                findings.append("file:" + relative + "/known_secret_pattern")
        elif path.suffix == ".docx":
            with zipfile.ZipFile(path) as archive:
                for part in archive.namelist():
                    if part.endswith(".xml"):
                        document_parts += 1
                        if SECRET.search(archive.read(part).decode("utf-8", errors="replace")):
                            findings.append("docx:" + relative + "/" + part)
    result = {"finding_locations": sorted(set(findings)), "sqlite_json_fields_scanned": json_fields,
              "text_files_scanned": text_files, "docx_parts_scanned": document_parts,
              "scientific_conversations": sessions, "unbound_runs": unrelated}
    if findings:
        raise ValueError("Private-content checks failed at names only: " + ", ".join(result["finding_locations"]))
    return result


def finalize(staging: Path, output: Path) -> dict:
    manifest = json.loads((staging / "demo-manifest.json").read_text("utf-8"))
    with closing(sqlite3.connect(staging / "yzpt.db")) as db:
        runs = [json.loads(row[0]) for row in db.execute("SELECT data FROM agent_run")]
        business = next((run for run in runs if run.get("prompt", "").startswith("核对当前观测已有的覆盖度")), None)
        if business:
            scene = next(scene for scene in manifest["scenes"] if scene["id"] == "agentic")
            scene |= {"conversation_id": business["conversation_id"], "run_id": business["id"],
                      "observation_id": business["observation_id"]}
        titles = {}
        for identifier, raw in db.execute("SELECT id,data FROM entity WHERE kind='agent_session'").fetchall():
            value = json.loads(raw)
            titles[identifier] = value.get("title")
            title = "覆盖度与 ExG 相关分析" if business and identifier == business["conversation_id"] else "模型结果与数据核验"
            value["title"] = title
            db.execute("UPDATE entity SET name=?,data=? WHERE id=?", (title, json.dumps(value, ensure_ascii=False), identifier))
        db.commit()
        db.execute("PRAGMA journal_mode=DELETE")
    manifest["curation"]["original_scientific_session_titles"] = titles
    manifest["privacy_checks"] = validate_private_content(staging)
    source = Path(manifest["source_project"])
    if digest(source / "yzpt.db") != manifest["source_sha256"]:
        raise ValueError("The source database changed before finalization")
    files = [path for path in staging.rglob("*") if path.is_file() and path.name != "demo-manifest.json"]
    manifest["files"] = [{"path_rel": path.relative_to(staging).as_posix(), "sha256": digest(path),
                           "size_bytes": path.stat().st_size} for path in sorted(files)]
    dump(staging / "demo-manifest.json", manifest)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from app.demo import _read_manifest, _validate_seed

    _validate_seed(staging, _read_manifest(staging))
    # sqlite3 connection context managers commit but do not close; dispose any
    # helper-owned unreachable read connections before a Windows directory rename.
    gc.collect()
    output.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(5):
        try:
            staging.rename(output)
            break
        except PermissionError:
            if attempt == 4:
                raise
            gc.collect()
            time.sleep(0.1 * (attempt + 1))
    summary = {"output": str(output), "source_project": str(source),
               "source_sha256": manifest["source_sha256"],
               "source_unchanged": manifest["curation"]["source_hashes_unchanged"],
               "self_contained": True, "file_count": len(files) + 1,
               "size_bytes": sum(path.stat().st_size for path in output.rglob("*") if path.is_file()),
               "database_sha256": digest(output / "yzpt.db"), "manifest_sha256": digest(output / "demo-manifest.json"),
               "scenes": manifest["scenes"], "curation": manifest["curation"],
               "privacy_checks": manifest["privacy_checks"], "backend_contract_validated": True}
    dump(Path(__file__).resolve().parents[2] / "artifacts/demo/preparation.json", summary)
    return summary


def select_records(db: sqlite3.Connection, source: Path):
    entities = {row["id"]: dict(row) | {"value": json.loads(row["data"])}
                for row in db.execute("SELECT * FROM entity WHERE deleted_at IS NULL")}
    measurements = [row for row in entities.values() if row["kind"] == "trait_measurement"]
    observations = {row["value"]["observation_id"] for row in measurements}
    if not observations:
        raise ValueError("The source has no real saved measurements")
    plots = {row["plot_id"] for row in (item["value"] for item in measurements)}
    plot_rows = [dict(row) for row in db.execute("SELECT * FROM plot") if row["id"] in plots]
    if len(plot_rows) != len(plots):
        raise ValueError("A saved measurement refers to a missing plot")
    keep = {row["id"] for row in entities.values() if row["kind"] in ROOT_KINDS
            and (not row["value"].get("observation_id")
                 or row["value"].get("observation_id") in observations)}
    keep |= {row["id"] for row in entities.values() if row["kind"] in {"project", "sensor"}}
    keep |= observations | {entities[item]["parent_id"] for item in observations}
    keep |= {row["field_id"] for row in plot_rows}
    keep |= {row["id"] for row in entities.values() if row["kind"] == "dataset"
             and row["parent_id"] in observations and row["value"].get("kind") == "raster"
             and row["value"].get("role") == "source"}
    missing_vectors = {identifier for identifier, row in entities.items()
                       if row["kind"] == "dataset" and row["value"].get("kind") == "vector"
                       and not (source / row["value"]["path_rel"]).is_file()}
    keep -= missing_vectors
    all_ids = set(entities) - missing_vectors
    while True:
        expanded = keep | {identifier for current in keep for identifier in references(entities[current]["value"], all_ids)}
        expanded |= {entities[current]["parent_id"] for current in expanded
                     if entities[current]["parent_id"] in all_ids}
        if expanded == keep:
            break
        keep = expanded
    first_measurement = min(row["created_at"] for row in measurements)
    runs = [dict(row) | {"value": json.loads(row["data"])} for row in db.execute("SELECT * FROM agent_run")]
    runs = [row for row in runs if row["value"].get("observation_id") in observations
            and row["value"].get("created_at", "") >= first_measurement
            and row["value"].get("status") == "completed"]
    run_ids = {row["id"] for row in runs}
    sessions = {row["value"]["conversation_id"] for row in runs}
    keep |= sessions
    jobs = {identifier for identifier in keep if entities[identifier]["kind"] == "job"}
    for row in entities.values():
        if row["kind"] != "artifact" or (row["parent_id"] not in jobs
                                          and row["value"].get("run_id") not in run_ids):
            continue
        relative = row["value"].get("path_rel")
        if (relative and permitted(relative)
            and (db_source := db.execute("PRAGMA database_list").fetchone()["file"])
            and (Path(db_source).parent / relative).is_file()):
            keep.add(row["id"])
    keep = {identifier for identifier in keep if entities[identifier]["kind"] not in {
        "audit", "draft", "view_state", "agent_script_tool", "agent_memory", "agent_folder"}}
    return entities, keep, plot_rows, runs, jobs, observations


def raster_crop(source: Path, destination: Path, dataset: dict, plot_rows: list[dict], proofs: list[dict]):
    with rasterio.open(source) as src:
        geometries = []
        for row in plot_rows:
            if row["observation_id"] != dataset["parent_id"]:
                continue
            crs = CRS.from_user_input(row["crs"])
            crs = crs.sub_crs_list[0] if crs.is_compound else crs
            transformer = Transformer.from_crs(crs, src.crs, always_xy=True)
            geometry = transform(force_2d(shape(json.loads(row["geom"]))), lambda coordinates, transformer=transformer:
                                 np.column_stack(transformer.transform(coordinates[:, 0], coordinates[:, 1])))
            geometries.append(mapping(geometry))
        if not geometries:
            raise ValueError("Cannot crop a source raster without its saved plot geometry")
        window = geometry_window(src, geometries, pad_x=64, pad_y=64).intersection(Window(0, 0, src.width, src.height))
        window = Window(int(window.col_off), int(window.row_off), int(window.width), int(window.height))
        original_hash = digest(source)
        temporary = destination.with_suffix(".window.tif")
        profile = src.profile | {"driver": "GTiff", "width": int(window.width), "height": int(window.height),
                                 "transform": src.window_transform(window), "tiled": True,
                                 "blockxsize": 256, "blockysize": 256, "compress": "deflate"}
        with rasterio.open(temporary, "w", **profile) as dst:
            for _, block in dst.block_windows(1):
                offset = Window(block.col_off + window.col_off, block.row_off + window.row_off,
                                block.width, block.height)
                dst.write(src.read(window=offset), window=block)
                if any(MaskFlags.per_dataset in flags for flags in src.mask_flag_enums):
                    dst.write_mask(src.dataset_mask(window=offset), window=block)
            dst.descriptions, dst.scales, dst.offsets = src.descriptions, src.scales, src.offsets
            dst.colorinterp = src.colorinterp
            dst.update_tags(**src.tags())
            for index in range(1, src.count + 1):
                dst.update_tags(index, **src.tags(index))
        raster_copy(temporary, destination, driver="COG", compress="DEFLATE", blocksize=256,
                    overview_resampling="NEAREST", BIGTIFF="IF_SAFER", NUM_THREADS="2")
        with rasterio.open(destination) as cropped:
            for _, block in cropped.block_windows(1):
                offset = Window(block.col_off + window.col_off, block.row_off + window.row_off,
                                block.width, block.height)
                if not np.array_equal(src.read(window=offset), cropped.read(window=block), equal_nan=True):
                    raise ValueError("A cropped raster pixel differs from the original exact window")
                if not np.array_equal(src.dataset_mask(window=offset), cropped.dataset_mask(window=block)):
                    raise ValueError("A cropped raster nodata mask differs from the original exact window")
                if not np.array_equal(src.read_masks(window=offset), cropped.read_masks(window=block)):
                    raise ValueError("A cropped raster per-band nodata mask differs from the original exact window")
            value = dataset["value"]
            value["size_bytes"] = destination.stat().st_size
            value["bbox"] = list(transform_bounds(cropped.crs, "EPSG:4326", *cropped.bounds, densify_pts=21))
            value["meta"] |= {"width": cropped.width, "height": cropped.height,
                              "overviews": cropped.overviews(1)}
            sampled = cropped.read(out_shape=(cropped.count, min(cropped.height, 512), min(cropped.width, 512)),
                                   masked=True, resampling=Resampling.nearest)
            stats = []
            for band in sampled:
                valid = band.compressed()
                valid = valid[np.isfinite(valid)]
                stats.append({"min": float(valid.min()) if valid.size else 0,
                              "max": float(valid.max()) if valid.size else 1,
                              "p2": float(np.percentile(valid, 2)) if valid.size else 0,
                              "p98": float(np.percentile(valid, 98)) if valid.size else 1,
                              "mean": float(valid.mean()) if valid.size else 0,
                              "std": float(valid.std()) if valid.size else 0})
            value["meta"]["statistics"] = stats
            thumb = destination.parents[1] / "thumbnails" / (dataset["id"] + ".png")
            thumb.parent.mkdir(exist_ok=True)
            rgb = np.zeros((*sampled.shape[1:], 3), dtype="uint8")
            for channel in range(3):
                index = channel if cropped.count >= 3 else 0
                low, high = stats[index]["p2"], stats[index]["p98"]
                rgb[:, :, channel] = np.clip((sampled[index].filled(low) - low) /
                                             max(high - low, 1e-9) * 255, 0, 255).astype("uint8")
            Image.fromarray(rgb).save(thumb)
            value["thumbnail_rel"] = thumb.relative_to(destination.parents[1]).as_posix()
        proof = {"dataset_id": dataset["id"], "source_path_rel": dataset["value"]["path_rel"],
                 "source_sha256": original_hash, "window": [int(window.col_off), int(window.row_off),
                 int(window.width), int(window.height)], "padding_pixels": 64,
                 "crop_sha256": digest(destination), "pixel_equality": True,
                 "mask_equality": True, "per_band_mask_equality": True,
                 "source_unchanged": digest(source) == original_hash}
        value["meta"]["demo_source_window"] = proof
        proofs.append(proof)
    # The staging file belongs to this one invocation and is no longer referenced.
    temporary.unlink()
    temporary.with_suffix(temporary.suffix + ".msk").unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if not (source / "yzpt.db").is_file() or output.exists() or output.is_relative_to(source):
        raise ValueError("Source must be a workspace; output must be a new directory outside it")
    source_sha = digest(source / "yzpt.db")
    repository = Path(__file__).resolve().parents[2]
    staging_parent = repository / "artifacts/demo/preparing" if output.is_relative_to(repository) else output.parent
    staging = staging_parent / (output.name + ".preparing-" + uuid.uuid4().hex[:8])
    staging.mkdir(parents=True)
    for directory in ("rasters", "pointclouds", "tables", "thumbnails", "results", "reports"):
        (staging / directory).mkdir()
    source_connection = sqlite3.connect(f"file:{(source / 'yzpt.db').as_posix()}?mode=ro", uri=True)
    with source_connection, sqlite3.connect(staging / "yzpt.db") as snapshot:
        source_connection.backup(snapshot)
    source_connection.close()
    with sqlite3.connect(staging / "yzpt.db") as db:
        db.row_factory = sqlite3.Row
        entities, keep, plot_rows, runs, jobs, observations = select_records(db, source)
        # The backup is in staging; artifact checks must resolve against the source.
        for row in entities.values():
            if row["kind"] == "artifact" and (row["parent_id"] in jobs
                    or row["value"].get("run_id") in {item["id"] for item in runs}):
                relative = row["value"].get("path_rel")
                if relative and permitted(relative) and (source / relative).is_file():
                    keep.add(row["id"])
        artifacts = {identifier for identifier in keep if entities[identifier]["kind"] == "artifact"}
        for identifier in keep:
            row = entities[identifier]
            row["value"] = clean(row["value"], source)
            if row["kind"] == "agent_session":
                row["value"]["folder_id"] = None
            if row["kind"] == "job":
                result = row["value"].get("result") or {}
                result["artifact_ids"] = [value for value in result.get("artifact_ids", []) if value in artifacts]
            if row["kind"] == "project":
                row["name"] = row["value"]["name"] = "盐城小麦 · 真实数据"
        referenced = {relative for identifier in keep for relative in paths(entities[identifier]["value"])}
        event_rows = []
        run_ids = {row["id"] for row in runs}
        for row in db.execute("SELECT * FROM run_event"):
            value = json.loads(row["data"])
            job_id = value.get("job_id") or value.get("payload", {}).get("id")
            if row["run_id"] in run_ids or job_id in jobs:
                event_rows.append(dict(row) | {"value": clean(value, source)})
        for row in event_rows:
            referenced.update(paths(row["value"]))
        checkpoint_rows = [dict(row) for row in db.execute("SELECT * FROM agent_checkpoint") if row["run_id"] in run_ids]
        for row in checkpoint_rows:
            row["value"] = clean(json.loads(row["data"]), source, checkpoint=True)
            referenced.update(paths(row["value"]))
        proofs = []
        cropped = set()
        dataset_by_path = {entities[identifier]["value"]["path_rel"]: entities[identifier]
                           for identifier in keep if entities[identifier]["kind"] == "dataset"}
        original_file_hashes = {}
        file_transformations = []
        for relative in sorted(referenced):
            original = local_file(source, relative)
            destination = local_file(staging, relative)
            if not original.is_file():
                if destination.is_file():
                    file_transformations.append({"path_rel": relative, "reason": "thumbnail derived from exact raster window"})
                    continue
                raise FileNotFoundError(f"A selected formal reference is missing: {relative}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            dataset = dataset_by_path.get(relative)
            if dataset and dataset["value"].get("kind") == "raster" and dataset["value"].get("role") == "source" and original.stat().st_size > 20 * 1024**2:
                raster_crop(original, destination, dataset, plot_rows, proofs)
                original_file_hashes[relative] = proofs[-1]["source_sha256"]
                cropped.add(relative)
            else:
                original_file_hashes[relative] = digest(original)
                if not destination.exists():
                    if original.suffix.lower() == ".json":
                        original_value = json.loads(original.read_text("utf-8-sig"))
                        cleaned = clean(original_value, source)
                        if cleaned != original_value:
                            dump(destination, cleaned)
                            file_transformations.append({"path_rel": relative,
                                "source_sha256": original_file_hashes[relative],
                                "reason": "remove connection settings and normalize executable references"})
                        else:
                            shutil.copyfile(original, destination)
                    else:
                        shutil.copyfile(original, destination)
        # New thumbnails and crop metadata are now part of the formal data references.
        for identifier in keep:
            if entities[identifier]["kind"] == "artifact":
                value = entities[identifier]["value"]
                if value.get("path_rel") and (staging / value["path_rel"]).is_file() and (
                    digest(staging / value["path_rel"]) != value["sha256"]
                ):
                    value["demo_original_sha256"] = value["sha256"]
                    value["sha256"] = digest(staging / value["path_rel"])
                    value["size_bytes"] = (staging / value["path_rel"]).stat().st_size
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("DELETE FROM entity")
        columns = [row["name"] for row in db.execute("PRAGMA table_info(entity)")]
        for identifier in sorted(keep):
            row = entities[identifier]
            row["data"] = json.dumps(row["value"], ensure_ascii=False, allow_nan=False)
            db.execute(f"INSERT INTO entity ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                       [row[column] for column in columns])
        db.execute("DELETE FROM plot")
        plot_columns = [row["name"] for row in db.execute("PRAGMA table_info(plot)")]
        for row in plot_rows:
            db.execute(f"INSERT INTO plot ({','.join(plot_columns)}) VALUES ({','.join('?' for _ in plot_columns)})",
                       [row[column] for column in plot_columns])
        db.execute("DELETE FROM agent_run")
        for row in runs:
            value = clean(row["value"], source)
            db.execute("INSERT INTO agent_run(id,request_id,payload_hash,predecessor_run_id,data) VALUES(?,?,?,?,?)",
                       (row["id"], row["request_id"], row["payload_hash"], None,
                        json.dumps(value, ensure_ascii=False, allow_nan=False)))
        db.execute("DELETE FROM run_event")
        for row in event_rows:
            db.execute("INSERT INTO run_event(event_id,run_id,data) VALUES(?,?,?)",
                       (row["event_id"], row["run_id"], json.dumps(row["value"], ensure_ascii=False)))
        db.execute("DELETE FROM agent_checkpoint")
        for row in checkpoint_rows:
            db.execute("INSERT INTO agent_checkpoint(run_id,sdk_version,data) VALUES(?,?,?)",
                       (row["run_id"], row["sdk_version"], json.dumps(row["value"], ensure_ascii=False)))
        db.execute("DELETE FROM control_request")
        db.execute("DELETE FROM tool_effect")
        db.commit()
        db.execute("VACUUM")
        db.execute("PRAGMA journal_mode=DELETE")
        selected_entities = [entities[identifier] for identifier in sorted(keep)]
        for row in selected_entities:
            for relative in paths(row["value"]):
                if not local_file(staging, relative).is_file():
                    raise ValueError(f"The seed is not self-contained: {relative}")
        ordered_observations = sorted(observations, key=lambda value: entities[value]["value"].get("observed_at", ""))
        observation = ordered_observations[0]
        rgb = min((row for row in selected_entities if row["kind"] == "dataset" and row["parent_id"] == observation
                   and row["value"].get("role") == "source" and row["value"].get("meta", {}).get("data_role") == "rgb"),
                  key=lambda row: row["created_at"])
        pointcloud = next(row for row in selected_entities if row["kind"] == "pointcloud_result")
        regression = max((row for row in selected_entities if row["kind"] == "raster_regression"), key=lambda row: row["created_at"])
        model = next(row for row in selected_entities if row["kind"] == "trait_measurement" and row["value"]["trait"] == "phenology_stage")
        latest_run = max(runs, key=lambda row: row["value"]["created_at"])
        scene_values = {
            "map": {"observation_id": observation, "dataset_id": rgb["id"]},
            "plots": {"observation_id": observation, "dataset_id": rgb["id"]},
            "measurements": {"observation_id": observation},
            "models": {"observation_id": model["value"]["observation_id"], "entity_id": model["id"]},
            "pointcloud": {"observation_id": pointcloud["value"]["observation_id"],
                           "dataset_id": pointcloud["value"]["dataset_id"], "entity_id": pointcloud["id"]},
            "regression": {"observation_id": regression["value"]["observation_id"], "entity_id": regression["id"]},
            "agentic": {"observation_id": latest_run["value"]["observation_id"],
                        "conversation_id": latest_run["value"]["conversation_id"], "run_id": latest_run["id"]},
        }
    db.close()
    privacy = validate_private_content(staging)
    files = [path for path in staging.rglob("*") if path.is_file()]
    stable = all(digest(source / relative) == value for relative, value in original_file_hashes.items())
    unchanged_db = digest(source / "yzpt.db") == source_sha
    if not stable or not unchanged_db:
        raise ValueError("A source file changed while preparing the demo; retry after the source is idle")
    manifest = {"schema_version": 1, "name": "盐城小麦 · 真实数据", "version": "1.0.0",
                "source_project": str(source), "source_sha256": source_sha,
                "scenes": [{"id": name, "available": True, **value} for name, value in scene_values.items()],
                "curation": {"observation_count": len(observations), "plot_records": len(plot_rows),
                    "physical_plot_codes": len({row["plot_code"] for row in plot_rows}),
                    "entity_counts": dict(Counter(entities[value]["kind"] for value in keep)),
                    "source_hashes_unchanged": stable and unchanged_db,
                    "omitted": ["unused observations and plots", "missing original vectors", "drafts and view settings",
                        "unrelated/personal/home conversations", "credentials and model connection settings",
                        "provider protocol blobs and checkpoint instructions", "cache and publication journals"],
                    "limits": ["Historic measurements retain the original full-input SHA; demo raster windows are lossless derived copies",
                        "94 point-cloud structures are unvalidated candidates, not a true leaf count",
                        "Regression negative holdout R2 is preserved; no scores or labels were fabricated"]},
                "raster_windows": proofs,
                "file_transformations": file_transformations,
                "privacy_checks": privacy,
                "files": [{"path_rel": path.relative_to(staging).as_posix(), "sha256": digest(path),
                           "size_bytes": path.stat().st_size} for path in sorted(files)]}
    dump(staging / "demo-manifest.json", manifest)
    summary = finalize(staging, output)
    dump(Path(__file__).resolve().parents[2] / "artifacts/demo/preparation.json", summary)
    print(json.dumps(summary, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
