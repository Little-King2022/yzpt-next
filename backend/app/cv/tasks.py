"""Modelling tasks (`cv_task`) and the stage view derived from saved workshop entities.

The stage list is a projection of actual records, not a workflow the Agent must follow.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core import UserError
from ..db import Workspace

TaskType = Literal[
    "object_detection", "instance_segmentation", "semantic_segmentation", "image_classification",
]
StageName = Literal["search", "applicability", "annotation_spec", "annotation", "training",
                    "evaluation", "registration", "monitoring"]
StageState = Literal["pending", "active", "done", "attention"]
STAGES: tuple[StageName, ...] = ("search", "applicability", "annotation_spec", "annotation",
                                 "training", "evaluation", "registration", "monitoring")
TASK_KINDS = ("cv_dataset", "cv_snapshot", "cv_training_run", "cv_candidate", "cv_evaluation",
              "model_release", "cv_applicability", "cv_feature_set", "annotation_spec", "drift_report")


class Applicability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    crop: str | None = Field(default=None, max_length=60)
    view: str | None = Field(default=None, max_length=60, description="e.g. UAV nadir, ground oblique")
    sensor: str | None = Field(default=None, max_length=60)
    gsd_cm: list[float] | None = Field(default=None, min_length=2, max_length=2)
    growth_stages: list[str] = Field(default_factory=list, max_length=20)


class CandidateReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["library", "huggingface"]
    id: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=300)


class CvTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    task_type: TaskType
    classes: list[str] = Field(default_factory=list, max_length=200)
    description: str = Field(default="", max_length=2000)
    applicability: Applicability = Field(default_factory=Applicability)
    origin: dict = Field(default_factory=dict, description="Project/run that handed over the task")


class CvTaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    classes: list[str] | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    applicability: Applicability | None = None
    status: Literal["active", "archived"] | None = None
    references: list[CandidateReference] | None = Field(default=None, max_length=30)


class StageView(BaseModel):
    stage: StageName
    state: StageState
    count: int = 0
    updated_at: str | None = None


class CvTaskView(BaseModel):
    id: str
    name: str
    task_type: TaskType
    classes: list[str]
    description: str
    applicability: dict
    status: str
    origin: dict
    references: list[dict]
    conversation_ids: list[str]
    created_at: str
    updated_at: str
    stages: list[StageView]
    counts: dict[str, int]


def create_task(ws: Workspace, body: CvTaskCreate) -> CvTaskView:
    record = ws.add("cv_task", body.model_dump(mode="json") | {
        "status": "active", "references": [], "conversation_ids": []})
    return task_view(ws, record["id"])


def update_task(ws: Workspace, task_id: str, body: CvTaskUpdate, revision: str | None = None) -> CvTaskView:
    ws.get("cv_task", task_id)
    change = body.model_dump(mode="json", exclude_none=True)
    ws.update("cv_task", task_id, change, revision=revision)
    return task_view(ws, task_id)


def list_tasks(ws: Workspace, include_archived: bool = False) -> list[CvTaskView]:
    return [task_view(ws, record["id"], record) for record in reversed(ws.list("cv_task"))
            if include_archived or record["data"].get("status") != "archived"]


def link_conversation(ws: Workspace, task_id: str, conversation_id: str) -> None:
    with ws.lock:
        for other in ws.list("cv_task"):
            conversations = list(other["data"].get("conversation_ids", []))
            if other["id"] != task_id and conversation_id in conversations:
                ws.update("cv_task", other["id"], {
                    "conversation_ids": [item for item in conversations if item != conversation_id],
                })
        record = ws.get("cv_task", task_id)
        conversations = list(record["data"].get("conversation_ids", []))
        if conversation_id not in conversations:
            ws.update("cv_task", task_id, {"conversation_ids": [*conversations, conversation_id]})


def task_for_conversation(ws: Workspace, conversation_id: str) -> str | None:
    # Legacy records may contain the same conversation on several tasks. The newest task is the
    # least surprising continuation target; new links are exclusive via link_conversation().
    for record in reversed(ws.list("cv_task")):
        if conversation_id in record["data"].get("conversation_ids", []):
            return record["id"]
    return None


def _children(ws: Workspace, task_id: str) -> dict[str, list[dict]]:
    children = {kind: ws.list(kind, task_id) for kind in TASK_KINDS}
    # Evaluations hang under their candidate, not under the task.
    children["cv_evaluation"] = [item for candidate in children["cv_candidate"]
                                 for item in ws.list("cv_evaluation", candidate["id"])]
    return children


def _stage(records: list[dict], done: bool, active: bool = False, attention: bool = False) -> dict:
    return {"state": "attention" if attention else "active" if active else "done" if done else "pending",
            "count": len(records), "updated_at": max((item["updated_at"] for item in records), default=None)}


def task_view(ws: Workspace, task_id: str, record: dict | None = None) -> CvTaskView:
    record = record or ws.get("cv_task", task_id)
    data = record["data"]
    children = _children(ws, task_id)
    runs = children["cv_training_run"]
    jobs = {}
    for item in runs:
        job_id = item["data"].get("job_id")
        if job_id:  # Example runs carry no Job.
            try:
                jobs[job_id] = ws.get("job", job_id)["data"]["state"]
            except UserError:
                jobs[job_id] = "missing"
    running = any(state in {"queued", "running"} for state in jobs.values())
    latest_failed = bool(runs) and runs[-1]["data"].get("job_id") is not None and (
        jobs.get(runs[-1]["data"]["job_id"]) == "failed")
    datasets = children["cv_dataset"]
    labelled = any(item["data"].get("object_count", 0) for item in datasets)
    evaluations = children["cv_evaluation"]
    releases = children["model_release"]
    stages = {
        "search": _stage(data.get("references", []) and [record] or [],
                         bool(data.get("references"))),
        "applicability": _stage(children["cv_applicability"], bool(children["cv_applicability"])),
        "annotation_spec": _stage(children["annotation_spec"], bool(children["annotation_spec"])),
        "annotation": _stage(datasets, labelled, active=bool(datasets) and not labelled,
                             attention=any(item["data"].get("pending_count") for item in datasets)),
        "training": _stage(runs, bool(children["cv_candidate"]), active=running, attention=latest_failed),
        "evaluation": _stage(evaluations, bool(evaluations)),
        "registration": _stage(releases, any(item["data"].get("action") == "register" for item in releases)),
        "monitoring": _stage(children["drift_report"], bool(children["drift_report"])),
    }
    return CvTaskView(
        id=record["id"], name=record["name"], task_type=data["task_type"],
        classes=data.get("classes", []), description=data.get("description", ""),
        applicability=data.get("applicability", {}), status=data.get("status", "active"),
        origin=data.get("origin", {}), references=data.get("references", []),
        conversation_ids=data.get("conversation_ids", []), created_at=record["created_at"],
        updated_at=record["updated_at"],
        stages=[StageView(stage=name, **stages[name]) for name in STAGES],
        counts={kind: len(items) for kind, items in children.items()},
    )


def task_instructions(ws: Workspace, task_id: str | None) -> str:
    """Fresh per-request facts of the bound modelling task for the CV Agent."""
    if not task_id:
        return ("No modelling task is bound to this conversation. Ask which task to work on, or "
                "create one with create_modelling_task after the user states the target.")
    try:
        view = task_view(ws, task_id)
    except UserError:
        return "The bound modelling task no longer exists. Ask the user to choose another task."
    stages = ", ".join(f"{item.stage}={item.state}({item.count})" for item in view.stages)
    return (f"Bound modelling task: {view.name} [task_id={view.id}], type={view.task_type}, "
            f"classes={view.classes}, applicability={view.applicability}, status={view.status}.\n"
            f"Stage facts: {stages}. Read task details with read_modelling_task before acting.")
