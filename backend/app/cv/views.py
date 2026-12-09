"""Bounded read models of the workshop for REST, the CV Agent and OpenUI cards."""

from __future__ import annotations

from pydantic import BaseModel

from ..core import UserError
from ..db import Workspace
from .applicability import ApplicabilityReport
from .embeddings import FeatureSummary
from .tasks import CvTaskView, task_view


class RecordSummary(BaseModel):
    id: str
    name: str
    parent_id: str | None
    created_at: str
    updated_at: str
    data: dict


class TrainingRunSummary(RecordSummary):
    job_state: str | None = None
    job_progress: float | None = None
    job_message: str | None = None
    resumable: bool = False


class CvReadinessItem(BaseModel):
    code: str
    stage: str
    available: bool
    reason: str
    action: str | None = None


class CvTaskReadiness(BaseModel):
    next_stage: str
    progress: int
    blockers: list[str]
    actions: list[CvReadinessItem]


class TaskDetail(BaseModel):
    task: CvTaskView
    datasets: list[RecordSummary]
    snapshots: list[RecordSummary]
    splits: list[RecordSummary]
    training_runs: list[TrainingRunSummary]
    candidates: list[RecordSummary]
    evaluations: list[RecordSummary]
    releases: list[RecordSummary]
    features: list[FeatureSummary] = []
    applicability_checks: list[ApplicabilityReport] = []
    readiness: CvTaskReadiness


DATASET_KEYS = ("format", "classes", "image_count", "object_count", "class_counts", "group_count",
                "source_splits", "group_by", "source_path", "annotation_set_id", "task_type",
                "pending_count", "issue_count")
SNAPSHOT_KEYS = ("name", "task_type", "classes", "image_count", "object_count", "class_counts",
                 "group_count", "group_keys", "dataset_id", "annotation_revision", "sha256")
SPLIT_KEYS = ("name", "snapshot_id", "strategy", "ratios", "seed", "group_key", "counts", "group_counts",
              "test_locked", "evaluation_count", "sha256")
RUN_KEYS = ("job_id", "job_ids", "split_id", "family", "base_repo", "base_file", "recipe",
            "candidate_ids", "val_metrics", "completed", "example")
CANDIDATE_KEYS = ("training_run_id", "split_id", "task_type", "classes", "family", "input_size",
                  "output_format", "val_metrics", "onnx_sha256", "size_bytes", "base", "epochs",
                  "completed_epoch", "elapsed_seconds", "registered_model_id", "latest_evaluation_id",
                  "labels", "feature_cache")
EVALUATION_KEYS = ("candidate_id", "split_id", "test_images", "test_groups", "metrics", "onnx_metrics",
                   "counts", "coverage", "parity", "per_class", "per_group", "failures", "conf", "iou", "report_rel")
RELEASE_KEYS = ("action", "model_id", "candidate_id", "evaluation_id", "slot", "previous", "reason", "at")


def _summary(record: dict, keys: tuple[str, ...]) -> RecordSummary:
    return RecordSummary(id=record["id"], name=record["name"], parent_id=record["parent_id"],
                         created_at=record["created_at"], updated_at=record["updated_at"],
                         data={key: record["data"][key] for key in keys if key in record["data"]})


def evaluation_summary(record: dict) -> RecordSummary:
    return _summary(record, EVALUATION_KEYS)


def task_detail(ws: Workspace, task_id: str) -> TaskDetail:
    view = task_view(ws, task_id)
    datasets = ws.list("cv_dataset", task_id)
    snapshots = ws.list("cv_snapshot", task_id)
    splits = [item for snapshot in snapshots for item in ws.list("cv_split", snapshot["id"])]
    candidates = ws.list("cv_candidate", task_id)
    evaluations = [item for candidate in candidates for item in ws.list("cv_evaluation", candidate["id"])]
    runs = []
    root = ws.require()
    for record in ws.list("cv_training_run", task_id):
        summary = TrainingRunSummary(**_summary(record, RUN_KEYS).model_dump())
        if not record["data"].get("job_id"):
            # Bundled example results were produced outside this workshop and carry no Job.
            completed = bool(record["data"].get("completed"))
            summary.job_state = "succeeded" if completed else "missing"
            summary.job_progress = 1.0 if completed else None
        else:
            try:
                job = ws.get("job", record["data"]["job_id"])["data"]
                summary.job_state, summary.job_progress = job["state"], job.get("progress")
                summary.job_message = job.get("message")
            except UserError:
                summary.job_state = "missing"
        summary.resumable = (summary.job_state in {"failed", "cancelled"}
                             and (root / record["data"]["run_rel"] / "train/weights/last.pt").is_file())
        runs.append(summary)
    detail = TaskDetail(
        task=view,
        datasets=[_summary(item, DATASET_KEYS) for item in datasets],
        snapshots=[_summary(item, SNAPSHOT_KEYS) for item in snapshots],
        splits=[_summary(item, SPLIT_KEYS) for item in splits],
        training_runs=runs,
        candidates=[_summary(item, CANDIDATE_KEYS) for item in candidates],
        evaluations=[evaluation_summary(item) for item in evaluations],
        releases=[_summary(item, RELEASE_KEYS) for item in ws.list("model_release", task_id)],
        features=[FeatureSummary.model_validate(item["data"])
                  for item in ws.list("cv_feature_set", task_id)[-20:]],
        applicability_checks=[ApplicabilityReport.model_validate(item["data"])
                              for item in ws.list("cv_applicability", task_id)[-10:]],
        readiness=CvTaskReadiness(next_stage="search", progress=0, blockers=[], actions=[]),
    )
    detail.readiness = task_readiness(detail)
    return detail


def task_readiness(detail: TaskDetail) -> CvTaskReadiness:
    """Derive actionable guidance from persisted facts without imposing a fixed workflow."""
    from .runtime import status

    completed = sum(item.state == "done" for item in detail.task.stages)
    runtime_state = status().state
    blockers: list[str] = []
    actions: list[CvReadinessItem] = []

    def add(code: str, stage: str, available: bool, reason: str, action: str | None = None) -> None:
        actions.append(CvReadinessItem(code=code, stage=stage, available=available,
                                       reason=reason, action=action))

    if not detail.task.references:
        add("search_models", "search", True, "尚未记录本地或 Hugging Face 候选", "discovery")
    if detail.datasets and not detail.applicability_checks:
        add("check_applicability", "applicability", runtime_state == "installed",
            "已有可选探针来源", "applicability")
    labelled_datasets = [item for item in detail.datasets if int(item.data.get("object_count", 0)) > 0]
    if not detail.datasets:
        blockers.append("缺少带真实标签的数据集")
        add("import_dataset", "annotation", True, "训练前需要导入真实标注数据", "datasets")
    elif not labelled_datasets:
        blockers.append("已导入数据集没有有效标注")
        add("review_annotations", "annotation", True, "待标注图像需要预标注或人工修正", "annotations")
    elif not detail.snapshots and all(item.data.get("pending_count", 0) for item in labelled_datasets):
        blockers.append("标注修订仍有待审核对象")
        add("review_annotations", "annotation", True, "先复核提案和检查队列", "annotations")
    elif not detail.snapshots:
        add("create_snapshot", "annotation", True, "数据集尚未冻结为不可变快照", "datasets")
    elif not detail.splits:
        add("create_split", "training", True, "尚未建立分组训练／验证／测试划分", "datasets")
    elif not detail.training_runs:
        ready = runtime_state == "installed"
        if not ready:
            blockers.append("训练运行时未就绪")
            add("install_runtime", "training", True, "PyTorch 训练运行时未就绪", "training")
        add("start_training", "training", ready, "已有冻结快照和独立划分", "training")
    else:
        active = next((item for item in detail.training_runs
                       if item.job_state in {"queued", "running"}), None)
        resumable = next((item for item in reversed(detail.training_runs) if item.resumable), None)
        if active:
            add("watch_training", "training", True, "训练作业正在运行", "training")
        elif resumable:
            add("resume_training", "training", runtime_state == "installed",
                "最近的训练可从完整检查点继续", "training")
        elif not detail.candidates:
            blockers.append("训练尚未产出候选模型")
            add("start_training", "training", runtime_state == "installed",
                "现有训练没有可评估候选", "training")
    unevaluated = [item for item in detail.candidates if not item.data.get("latest_evaluation_id")]
    if unevaluated:
        add("evaluate_candidate", "evaluation", runtime_state == "installed",
            f"{len(unevaluated)} 个候选尚未独立评估", "evaluation")
    registrable = []
    for candidate in detail.candidates:
        if candidate.data.get("registered_model_id"):
            continue
        evaluation = next((item for item in detail.evaluations
                           if item.id == candidate.data.get("latest_evaluation_id")), None)
        if evaluation and bool((evaluation.data.get("parity") or {}).get("passed")):
            registrable.append(candidate)
    if registrable:
        add("register_candidate", "registration", True,
            f"{len(registrable)} 个候选已通过独立评估与 ONNX 对拍", "models")

    next_stage = next((item.stage for item in detail.task.stages
                       if item.state in {"attention", "active"}), "")
    if not next_stage:
        next_stage = next((item.stage for item in detail.task.stages if item.state == "pending"), "monitoring")
    return CvTaskReadiness(next_stage=next_stage,
                           progress=round(completed / len(detail.task.stages) * 100),
                           blockers=blockers, actions=actions[:6])


def training_metrics(ws: Workspace, training_run_id: str, limit: int = 2000) -> list[dict]:
    import json

    record = ws.get("cv_training_run", training_run_id)
    path = ws.require() / record["data"]["run_rel"] / "metrics.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text("utf-8").splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows
