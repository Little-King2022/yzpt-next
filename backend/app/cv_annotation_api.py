"""Annotation stage routes shared by the Classic and Agentic workshop."""

from __future__ import annotations

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response

from . import schemas as s
from .core import Settings
from .cv import annotation_jobs, annotations
from .cv.annotation_schemas import (
    AnnotationCheckRequest,
    AnnotationDiff,
    AnnotationHistory,
    AnnotationImage,
    AnnotationQueue,
    AnnotationRevision,
    AnnotationSampleList,
    AnnotationSave,
    AnnotationSpec,
    AnnotationSpecView,
    IssueCode,
    RevisionAcceptance,
    SamAnnotationRequest,
    SamplingRequest,
)
from .cv.workspace import ModelOpsWorkspace
from .jobs import Jobs


def annotation_router(ws: ModelOpsWorkspace, jobs: Jobs, settings: Settings) -> APIRouter:
    router = APIRouter()

    @router.get("/tasks/{task_id}/annotation-spec")
    def annotation_spec(task_id: str) -> AnnotationSpecView | None:
        return annotations.read_spec(ws, task_id)

    @router.put("/tasks/{task_id}/annotation-spec")
    def save_annotation_spec(task_id: str, body: AnnotationSpec) -> AnnotationSpecView:
        return annotations.put_spec(ws, task_id, body)

    @router.get("/datasets/{dataset_id}/annotation/sampling")
    def sample_annotations(
        dataset_id: str, query: SamplingRequest = Query()
    ) -> AnnotationSampleList:
        return annotations.sample(ws, dataset_id, query)

    @router.get("/datasets/{dataset_id}/annotation/revisions")
    def annotation_history(dataset_id: str) -> AnnotationHistory:
        return annotations.history(ws, dataset_id)

    @router.get("/datasets/{dataset_id}/annotation/revisions/{revision}/diff")
    def annotation_diff(
        dataset_id: str,
        revision: int,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=25, ge=0, le=100),
    ) -> AnnotationDiff:
        return annotations.diff(ws, dataset_id, revision, offset, limit)

    @router.post("/datasets/{dataset_id}/annotation/revisions")
    def save_annotation(dataset_id: str, body: AnnotationSave) -> AnnotationRevision:
        return annotations.save(ws, dataset_id, body)

    @router.put("/datasets/{dataset_id}/annotation/accepted-revision")
    def accept_annotation_revision(dataset_id: str, body: RevisionAcceptance) -> AnnotationHistory:
        return annotations.accept_revision(ws, dataset_id, body.revision)

    @router.get("/datasets/{dataset_id}/annotation/queue")
    def annotation_queue(
        dataset_id: str,
        revision: int | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
        include_pending: bool = False,
        code: IssueCode | None = None,
    ) -> AnnotationQueue:
        return annotations.queue(
            ws, dataset_id, revision, offset, limit, include_pending=include_pending, code=code
        )

    @router.get("/datasets/{dataset_id}/annotation/images/{image_id}.jpg", response_class=Response)
    def annotation_image_preview(dataset_id: str, image_id: str, request: Request) -> Response:
        content, etag = annotations.render_image(ws, dataset_id, image_id)
        headers = {"Cache-Control": "private, max-age=3600", "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(content=content, media_type="image/jpeg", headers=headers)

    @router.get("/datasets/{dataset_id}/annotation/images/{image_id}")
    def annotation_image(
        dataset_id: str, image_id: str, revision: int | None = None
    ) -> AnnotationImage:
        return annotations.read_image(ws, dataset_id, image_id, revision)

    @router.get(
        "/datasets/{dataset_id}/annotation/images/{image_id}/masks/{object_id}.png",
        response_class=Response,
    )
    def annotation_mask_preview(
        dataset_id: str, image_id: str, object_id: str, revision: int = Query(ge=1)
    ) -> Response:
        content = annotations.render_mask(ws, dataset_id, image_id, object_id, revision)
        return Response(
            content=content,
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @router.post("/datasets/{dataset_id}/annotation/check", response_model=s.JobView)
    def check_annotations(
        dataset_id: str,
        body: AnnotationCheckRequest,
        idempotency_key: str | None = Header(default=None),
    ) -> dict:
        return annotation_jobs.submit_checks(
            ws,
            jobs,
            dataset_id,
            body,
            operation_key="classic:" + idempotency_key if idempotency_key else None,
        )

    @router.get("/annotation/sam3/access")
    def annotation_sam3_access() -> dict[str, str]:
        annotation_jobs.sam_access(settings)
        return {"state": "authorized"}

    @router.post("/datasets/{dataset_id}/annotation/sam3", response_model=s.JobView)
    def annotate_with_sam3(
        dataset_id: str,
        body: SamAnnotationRequest,
        idempotency_key: str | None = Header(default=None),
    ) -> dict:
        return annotation_jobs.submit_sam(
            ws,
            jobs,
            dataset_id,
            body,
            approved=body.approved,
            operation_key="classic:" + idempotency_key if idempotency_key else None,
        )

    return router
