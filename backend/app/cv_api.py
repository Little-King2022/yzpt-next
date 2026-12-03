"""REST routes of the global model workshop (D-70). Classic and Agentic views share them."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, Header, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from . import model_library
from . import schemas as s
from .core import Access, Settings, UserError
from .cv import hub, runtime, service
from .cv.applicability import ApplicabilityReport, ApplicabilityRequest, submit_check
from .cv.effect_preview import (
    EffectPreviewSet,
    PreviewMode,
    evaluation_previews,
    render_evaluation_preview,
    render_training_preview,
    training_previews,
)
from .cv.embeddings import FeatureRequest, submit_features
from .cv.examples import ExampleView
from .cv.preview import DatasetSamplePage, dataset_samples, render_sample
from .cv.schemas import (
    DatasetImportRequest,
    DatasetInspectRequest,
    DatasetSourceInspection,
    DefaultModelRequest,
    EvaluationRequest,
    ProjectSourceCatalog,
    RegisterRequest,
    SnapshotRequest,
    SplitRequest,
    TrainingRequest,
)
from .cv.tasks import CvTaskCreate, CvTaskUpdate, CvTaskView, create_task, list_tasks, update_task
from .cv.views import RecordSummary, TaskDetail, task_detail, training_metrics
from .cv.workspace import ModelOpsWorkspace
from .cv_annotation_api import annotation_router
from .jobs import Events, Jobs


class ModelDefaults(BaseModel):
    defaults: dict[str, str]
    history: list[dict]


class DeletedModel(BaseModel):
    deleted: bool
    model_id: str
    name: str
    task_id: str | None = None


class EventCursor(BaseModel):
    cursor: int


# Events.after reads at most this many persisted rows per call.
EVENT_BATCH = 1000


class TrainingMetric(BaseModel):
    epoch: int | None = None
    epochs: int | None = None
    metrics: dict[str, float] = {}
    elapsed_seconds: float | None = None
    final: bool = False


def cv_router(ws: ModelOpsWorkspace, jobs: Jobs, events: Events, access: Access,
              settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/cv", tags=["model-workshop"])

    @router.get("/runtime", response_model=runtime.CvRuntimeStatus)
    def runtime_status() -> runtime.CvRuntimeStatus:
        return runtime.status()

    @router.post("/runtime:install", response_model=s.JobView)
    def install_runtime(idempotency_key: str | None = Header(default=None)) -> dict:
        return service.submit_runtime_install(
            ws, jobs, operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.get("/hub/settings", response_model=hub.HubSettings)
    def hub_settings() -> hub.HubSettings:
        return hub.hub_settings(settings)

    @router.put("/hub/settings", response_model=hub.HubSettings)
    def put_hub_settings(body: hub.HubSettingsUpdate) -> hub.HubSettings:
        return hub.update_hub_settings(settings, body)

    @router.get("/hub/models", response_model=list[hub.HubModelSummary])
    def hub_models(query: str | None = None, task: str | None = None, library: str | None = None,
                   limit: int = 20) -> list[hub.HubModelSummary]:
        return hub.search_models(settings, query=query, task=task, library=library, limit=limit)

    @router.get("/hub/datasets", response_model=list[hub.HubDatasetSummary])
    def hub_datasets(query: str | None = None, task: str | None = None,
                     limit: int = 20) -> list[hub.HubDatasetSummary]:
        return hub.search_datasets(settings, query=query, task=task, limit=limit)

    @router.get("/tasks", response_model=list[CvTaskView])
    def tasks(include_archived: bool = False) -> list[CvTaskView]:
        from .cv.examples import seed

        seed(ws.ensure(), jobs)
        return list_tasks(ws, include_archived)

    @router.delete("/tasks/{task_id}", response_model=dict)
    def delete_task(task_id: str) -> dict:
        return service.delete_task(ws, jobs, task_id)

    @router.delete("/datasets/{dataset_id}", response_model=dict)
    def delete_dataset(dataset_id: str) -> dict:
        return service.delete_dataset(ws, jobs, dataset_id)

    @router.get("/examples", response_model=list[ExampleView])
    def examples() -> list[ExampleView]:
        from .cv.examples import list_examples

        return list_examples(ws.ensure())

    @router.post("/examples/{example_id}:install", response_model=s.JobView)
    def install_example(example_id: str) -> dict:
        from .cv.examples import install

        return install(ws.ensure(), jobs, example_id)

    @router.post("/tasks", response_model=CvTaskView)
    def add_task(body: CvTaskCreate) -> CvTaskView:
        return create_task(ws.ensure(), body)

    @router.get("/tasks/{task_id}", response_model=TaskDetail)
    def get_task(task_id: str) -> TaskDetail:
        return task_detail(ws.ensure(), task_id)

    @router.patch("/tasks/{task_id}", response_model=CvTaskView)
    def patch_task(task_id: str, body: CvTaskUpdate, if_match: str | None = Header(default=None)) -> CvTaskView:
        return update_task(ws.ensure(), task_id, body, if_match)

    @router.post("/datasets:import", response_model=s.JobView)
    def import_dataset(body: DatasetImportRequest, idempotency_key: str | None = Header(default=None)) -> dict:
        if body.path:
            access.selected_source(body.path)
        return service.submit_import(ws, jobs, body,
                                     operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.post("/datasets:inspect", response_model=DatasetSourceInspection)
    def inspect_dataset(body: DatasetInspectRequest) -> DatasetSourceInspection:
        if body.path:
            access.selected_source(body.path)
        return service.inspect_source(ws, body)

    @router.get("/datasets/project-source", response_model=ProjectSourceCatalog)
    def project_dataset_source(path: str) -> ProjectSourceCatalog:
        from .cv.project_source import catalog

        access.selected_source(path)
        return catalog(Path(path))

    @router.get("/datasets/{dataset_id}/samples", response_model=DatasetSamplePage)
    def samples(dataset_id: str, offset: int = 0, limit: int = 12) -> DatasetSamplePage:
        return dataset_samples(ws.ensure(), dataset_id, offset, limit)

    @router.get("/datasets/{dataset_id}/samples/{image_id}.jpg", response_class=Response)
    def sample_preview(dataset_id: str, image_id: str, request: Request,
                       overlay: bool = True, full: bool = False) -> Response:
        content, etag = render_sample(ws.ensure(), dataset_id, image_id, overlay=overlay, full=full)
        headers = {"Cache-Control": "private, max-age=3600", "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(content=content, media_type="image/jpeg", headers=headers)

    @router.post("/snapshots", response_model=RecordSummary)
    def snapshot(body: SnapshotRequest) -> dict:
        return service.create_snapshot(ws, body)

    @router.post("/splits", response_model=RecordSummary)
    def split(body: SplitRequest) -> dict:
        return service.create_split(ws, body)

    @router.post("/training", response_model=s.JobView)
    def train(body: TrainingRequest, idempotency_key: str | None = Header(default=None)) -> dict:
        return service.submit_training(ws, jobs, body,
                                       operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.post("/features", response_model=s.JobView)
    def features(body: FeatureRequest, idempotency_key: str | None = Header(default=None)) -> dict:
        return submit_features(ws, jobs, body,
                               operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.post("/applicability", response_model=s.JobView)
    def applicability(body: ApplicabilityRequest, idempotency_key: str | None = Header(default=None)) -> dict:
        if body.directory:
            access.selected_source(body.directory)
        return submit_check(ws, jobs, body,
                            operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.get("/applicability/{check_id}", response_model=ApplicabilityReport, response_model_exclude_none=True)
    def applicability_report(check_id: str) -> dict:
        return ws.ensure().get("cv_applicability", check_id)["data"]

    @router.get("/applicability/{check_id}/examples/{image_id}.jpg", response_class=Response)
    def applicability_example(check_id: str, image_id: str) -> Response:
        record = ws.ensure().get("cv_applicability", check_id)
        if not any(item["image_id"] == image_id for item in record["data"]["examples"]):
            raise UserError("未找到探针样例", "cv_probe_example_missing", 404)
        path = ws.require() / "results" / "cv-applicability" / record["id"] / "examples" / f"{image_id}.jpg"
        if not path.is_file():
            raise UserError("未找到探针样例", "cv_probe_example_missing", 404)
        return Response(path.read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @router.post("/training/{training_run_id}:resume", response_model=s.JobView)
    def resume(training_run_id: str, idempotency_key: str | None = Header(default=None)) -> dict:
        from .cv.schemas import ResumeRequest

        return service.submit_resume(ws, jobs, ResumeRequest(training_run_id=training_run_id),
                                     operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.get("/training/{training_run_id}/metrics", response_model=list[TrainingMetric])
    def metrics(training_run_id: str) -> list[dict]:
        return training_metrics(ws.ensure(), training_run_id)

    @router.get("/training/{training_run_id}/previews", response_model=EffectPreviewSet)
    def get_training_previews(training_run_id: str, offset: int = 0, limit: int = 4) -> EffectPreviewSet:
        return training_previews(ws.ensure(), training_run_id, offset=offset, limit=limit)

    @router.get("/training/{training_run_id}/previews/{image_id}.jpg", response_class=Response)
    def training_preview_image(
        training_run_id: str,
        image_id: str,
        request: Request,
        mode: PreviewMode = "prediction",
        full: bool = False,
        v: str | None = None,
    ) -> Response:
        content, etag = render_training_preview(
            ws.ensure(), training_run_id, image_id, mode=mode, full=full
        )
        cache = "private, max-age=3600" if v is not None else "private, no-cache"
        headers = {"Cache-Control": cache, "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(content=content, media_type="image/jpeg", headers=headers)

    @router.post("/evaluations", response_model=s.JobView)
    def evaluate(body: EvaluationRequest, idempotency_key: str | None = Header(default=None)) -> dict:
        return service.submit_evaluation(ws, jobs, body,
                                         operation_key="classic:" + idempotency_key if idempotency_key else None)

    @router.get("/evaluations/{evaluation_id}/previews", response_model=EffectPreviewSet)
    def get_evaluation_previews(evaluation_id: str, offset: int = 0, limit: int = 4) -> EffectPreviewSet:
        return evaluation_previews(ws.ensure(), evaluation_id, offset=offset, limit=limit)

    @router.get("/evaluations/{evaluation_id}/previews/{image_id}.jpg", response_class=Response)
    def evaluation_preview_image(
        evaluation_id: str,
        image_id: str,
        request: Request,
        mode: PreviewMode = "prediction",
        full: bool = False,
        v: str | None = None,
    ) -> Response:
        content, etag = render_evaluation_preview(
            ws.ensure(), evaluation_id, image_id, mode=mode, full=full
        )
        cache = "private, max-age=3600" if v is not None else "private, no-cache"
        headers = {"Cache-Control": cache, "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(content=content, media_type="image/jpeg", headers=headers)

    @router.post("/candidates/{candidate_id}:register", response_model=model_library.ModelAddin)
    def register(candidate_id: str, body: RegisterRequest) -> model_library.ModelAddin:
        if body.candidate_id != candidate_id:
            raise UserError("候选模型不一致", "candidate_mismatch")
        return service.register_candidate(ws, body)

    @router.get("/models", response_model=list[model_library.ModelAddin])
    def models() -> list[model_library.ModelAddin]:
        return model_library.scan(task=None)

    @router.get("/models/defaults", response_model=ModelDefaults)
    def defaults() -> dict:
        return model_library.read_defaults()

    @router.post("/models/defaults", response_model=dict)
    def set_default(body: DefaultModelRequest) -> dict:
        return service.set_default_model(ws, body)

    @router.delete("/models/{model_id}", response_model=DeletedModel)
    def delete_model(model_id: str) -> dict:
        return service.delete_model(ws, model_id)

    @router.get("/jobs", response_model=list[s.JobView])
    def list_jobs() -> list:
        ws.ensure()
        return jobs.list()

    @router.post("/jobs/{identifier}:cancel", response_model=s.JobView)
    def cancel(identifier: str) -> dict:
        ws.ensure()
        return jobs.cancel(identifier)

    @router.get("/events/cursor", response_model=EventCursor)
    def event_cursor() -> dict:
        """Latest persisted event id; views load their state after reading it, then stream from it."""
        return {"cursor": ws.ensure().event_cursor()}

    @router.get("/events")
    async def stream(request: Request, last_event_id: str = Header(default="0")):
        ws.ensure()

        async def generate():
            sequence = int(last_event_id) if last_event_id.isdigit() else 0
            while not await request.is_disconnected():
                # The workshop log also holds every Agent stream frame; read it off the event loop
                # and catch up without pausing while batches are full.
                batch = await asyncio.to_thread(events.after, sequence)
                for item in batch:
                    sequence = item["id"]
                    if item["event"] != "domain.changed" and not item["event"].startswith(("job.", "artifact.")):
                        continue
                    yield (f"id: {sequence}\nevent: {item['event']}\n"
                           f"data: {json.dumps(item['data'], ensure_ascii=False)}\n\n")
                if len(batch) >= EVENT_BATCH:
                    continue
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(generate(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    router.include_router(annotation_router(ws, jobs, settings))
    from .cv_image_study_api import image_study_router

    router.include_router(image_study_router(ws, jobs, access))
    return router
