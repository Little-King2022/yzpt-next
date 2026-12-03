"""Classic/Agentic image study routes in the global model workshop."""

from fastapi import APIRouter, Header
from fastapi.responses import FileResponse

from . import schemas
from .core import UserError, inside
from .cv import image_study as studies
from .cv import leaf_study


def image_study_router(ws, jobs, access) -> APIRouter:
    router = APIRouter(prefix="/image-studies")

    @router.post("/leaf:inspect", response_model=dict)
    def inspect_leaf(body: leaf_study.LeafImageSource):
        access.selected_source(body.source_dir)
        return leaf_study.inspect_images(body)

    @router.post("/leaf", response_model=schemas.JobView)
    def extract_leaf(body: leaf_study.LeafStudyRequest, idempotency_key: str | None = Header(default=None)):
        from pathlib import Path

        access.selected_source(body.source_dir)
        access.selected_source(str(Path(body.checkpoint).parent))
        return leaf_study.submit_extraction(ws.ensure(), jobs, body,
                                           operation_key=f"classic:{idempotency_key}" if idempotency_key else None)

    @router.post("/{study_id}:script", response_model=schemas.JobView)
    def script(study_id: str, body: leaf_study.ResearchScriptRequest,
               idempotency_key: str | None = Header(default=None)):
        return leaf_study.submit_script(ws.ensure(), jobs, study_id, body,
                                       operation_key=f"classic:{idempotency_key}" if idempotency_key else None)

    @router.get("", response_model=list[studies.ImageStudyView])
    def listing():
        return studies.list_studies(ws)

    @router.post(":inspect", response_model=dict)
    def inspect(body: studies.ImageSeriesSource):
        access.selected_source(body.source_dir)
        return studies.inspect_series(body)

    @router.post("", response_model=schemas.JobView)
    def extract(body: studies.ImageStudyRequest, idempotency_key: str | None = Header(default=None)):
        access.selected_source(body.source_dir)
        access.selected_source(body.model_dir)
        return studies.submit_extraction(ws, jobs, body,
                                         operation_key=f"classic:{idempotency_key}" if idempotency_key else None)

    @router.get("/{study_id}", response_model=studies.ImageStudyView)
    def detail(study_id: str):
        return studies.read_study(ws.ensure(), study_id)

    @router.post("/{study_id}:analyze", response_model=schemas.JobView)
    def analyze(study_id: str, body: studies.ImageStudyAnalysis,
                idempotency_key: str | None = Header(default=None)):
        return studies.submit_analysis(ws.ensure(), jobs, study_id, body,
                                       operation_key=f"classic:{idempotency_key}" if idempotency_key else None)

    @router.post("/{study_id}:reproduce", response_model=schemas.JobView)
    def reproduce(study_id: str, body: studies.ImageSeriesSource,
                  idempotency_key: str | None = Header(default=None)):
        access.selected_source(body.source_dir)
        return studies.reproduce(ws.ensure(), jobs, study_id, body,
                                 operation_key=f"classic:{idempotency_key}" if idempotency_key else None)

    @router.get("/{study_id}/file")
    def file(study_id: str, path: str):
        view = studies.read_study(ws.ensure(), study_id)
        if path not in view.files:
            raise UserError("文件不属于此结果", "image_series_file", 404)
        target = inside(ws.require(), path)
        return FileResponse(target, filename=target.name)

    return router
