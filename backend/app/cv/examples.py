"""Bundled model-workshop examples, described by `resources/examples/modelops/<id>/example.json`.

Nothing here names a specific example: every bundle declares its task, dataset, split and optional
results. A bundle is installed once into the workshop as an ordinary task through a `cv` Job; the
user can delete it like any task, after which it is not installed again unless asked for.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from ..core import UserError, now, uid
from ..db import Workspace
from .tasks import Applicability, TaskType


class ExampleTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    task_type: TaskType
    classes: list[str]
    description: str = ""
    applicability: Applicability = Field(default_factory=Applicability)


class ExampleDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    path: str
    format: Literal["yolo", "coco", "image_folder"]
    group_by: Literal["image", "directory", "pattern"] = "image"
    group_pattern: str | None = None


class ExampleResults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: str | None = None
    training: str | None = None
    evaluation: str | None = None


class ExampleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_: str = Field(alias="schema", pattern=r"^yzpt\.cv\.example/1$")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    version: str = Field(min_length=1, max_length=20)
    task: ExampleTask
    dataset: ExampleDataset
    split: str
    results: ExampleResults = Field(default_factory=ExampleResults)
    source: dict = Field(default_factory=dict)


class ExampleView(BaseModel):
    id: str
    version: str
    name: str
    task_type: str
    source: dict
    state: Literal["available", "installing", "installed", "failed", "dismissed"]
    task_id: str | None = None
    job_id: str | None = None


def directory() -> Path:
    import os

    from ..agent.skills import resource_root

    override = os.environ.get("YZPT_CV_EXAMPLES")
    return Path(override) if override else resource_root() / "examples" / "modelops"


def discover() -> list[tuple[ExampleManifest, Path]]:
    root = directory()
    found = []
    for path in sorted(root.glob("*/example.json")) if root.is_dir() else []:
        try:
            manifest = ExampleManifest.model_validate(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError) as error:
            logger.warning("Skipping model-workshop example {}: {}", path, error)
            continue
        if manifest.id != path.parent.name:
            logger.warning("Skipping example {}: id does not match its folder", path)
            continue
        found.append((manifest, path.parent))
    return found


def _records(ws: Workspace) -> dict[str, dict]:
    return {record["code"]: record for record in ws.list("cv_example")}


def _state(ws: Workspace, record: dict | None) -> tuple[str, str | None]:
    if record is None:
        return "available", None
    state = record["data"].get("state", "available")
    job_id = record["data"].get("job_id")
    if state == "installing" and job_id:
        try:
            job = ws.get("job", job_id)["data"]
        except UserError:
            return "failed", job_id
        if job["state"] in {"failed", "cancelled"}:
            return "failed", job_id
    return state, job_id


def list_examples(ws: Workspace) -> list[ExampleView]:
    records = _records(ws)
    views = []
    for manifest, _folder in discover():
        record = records.get(manifest.id)
        state, job_id = _state(ws, record)
        views.append(ExampleView(
            id=manifest.id, version=manifest.version, name=manifest.task.name,
            task_type=manifest.task.task_type, source=manifest.source, state=state,
            task_id=(record or {}).get("data", {}).get("task_id"), job_id=job_id))
    return views


def install(ws: Workspace, jobs, example_id: str, *, operation_key: str | None = None,
            owner_run_id: str | None = None) -> dict:
    """Submit the install Job; a second request while one is pending returns that Job."""
    manifest, folder = next(((item, path) for item, path in discover() if item.id == example_id),
                            (None, None))
    if manifest is None:
        raise UserError("示例不存在", "cv_example_missing", 404)
    with ws.lock:
        records = _records(ws)
        record = records.get(example_id)
        state, job_id = _state(ws, record)
        if state == "installing" and job_id:
            return ws.get("job", job_id)["data"]
        if state == "installed":
            raise UserError("示例已在模型工坊中", "cv_example_installed", 409)
        ids = {name: uid() for name in ("task_id", "dataset_id", "annotation_set_id", "snapshot_id",
                                        "split_id", "training_run_id", "candidate_id", "evaluation_id")}
        job = jobs.submit("cv", f"添加示例 {manifest.task.name}", {
            "op": "install_example", "example_id": manifest.id, "example_version": manifest.version,
            "example_dir": str(folder), **ids,
        }, operation_key=operation_key, owner_run_id=owner_run_id)
        data = {"state": "installing", "version": manifest.version, "job_id": job["id"],
                "task_id": None, "updated": now()}
        if record is None:
            ws.add("cv_example", data | {"code": manifest.id, "name": manifest.task.name})
        else:
            ws.update("cv_example", record["id"], data)
        return job


def seed(ws: Workspace, jobs) -> None:
    """Install every bundled example the workshop has never seen; deleted ones stay deleted."""
    records = _records(ws)
    for manifest, _folder in discover():
        if manifest.id in records:
            continue
        try:
            install(ws, jobs, manifest.id)
        except UserError as error:
            logger.warning("Example {} was not installed: {}", manifest.id, error.title)


def dismiss(ws: Workspace, task: dict) -> None:
    example = task["data"].get("example")
    if not example:
        return
    record = _records(ws).get(example.get("id"))
    if record:
        ws.update("cv_example", record["id"], {"state": "dismissed", "task_id": None, "updated": now()})
