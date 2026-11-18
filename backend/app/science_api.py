"""Classic adapters for shared, versioned phenotype services."""

from __future__ import annotations

from fastapi import APIRouter, Header

from .analysis.schemas import AnalysisRequest, AnalysisView, ReportRequest, ReportView
from .core import UserError
from .legacy_models.schemas import LegacyAlgorithmView, LegacyModelRequest
from .phenotyping.schemas import (
    AlgorithmView,
    MeasurementRequest,
    MeasurementView,
    RecipeReplayRequest,
    RecipeSaveRequest,
    RecipeView,
)
from .pointcloud.schemas import PointCloudInputView, PointCloudRequest, PointCloudResult
from .raster_regression.schemas import RasterRegressionRequest, RasterRegressionView
from .schemas import JobView


def science_router(workspace, jobs, plots, access=None) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def key(value: str | None) -> str | None:
        if value is not None and (not value.strip() or len(value) > 128):
            raise UserError("任务请求编号无效", "invalid_operation_key")
        return "classic:science:" + value if value else None

    @router.get("/phenotyping/algorithms", response_model=list[AlgorithmView])
    def algorithms():
        from .services.phenotyping import catalog

        return catalog()

    @router.post("/phenotyping/measurements", response_model=JobView)
    def measure(body: MeasurementRequest, idempotency_key: str | None = Header(default=None)):
        from .services.phenotyping import submit_measurement

        return submit_measurement(
            workspace, jobs, plots, body, operation_key=key(idempotency_key),
        )

    @router.get("/phenotyping/measurements", response_model=list[MeasurementView])
    def measurements(
        observation_id: str | None = None, experiment_id: str | None = None, latest: bool = True,
        job_id: str | None = None,
    ):
        from .services.phenotyping import list_measurements

        return list_measurements(
            workspace, observation_id=observation_id, experiment_id=experiment_id, latest=latest,
            job_id=job_id,
        )

    @router.get("/phenotyping/recipes", response_model=list[RecipeView])
    def recipes():
        from .services.phenotyping import list_recipes

        return list_recipes(workspace)

    @router.post("/phenotyping/recipes", response_model=RecipeView)
    def recipe(body: RecipeSaveRequest):
        from .services.phenotyping import save_recipe

        return save_recipe(workspace, body.job_id, body.name)

    @router.post("/phenotyping/recipes/{recipe_id}:run", response_model=JobView)
    def replay(
        recipe_id: str, body: RecipeReplayRequest,
        idempotency_key: str | None = Header(default=None),
    ):
        from .services.phenotyping import replay_recipe

        return replay_recipe(
            workspace, jobs, plots, recipe_id, body, operation_key=key(idempotency_key),
        )

    @router.post("/analysis", response_model=JobView)
    def analyze(body: AnalysisRequest, idempotency_key: str | None = Header(default=None)):
        from .services.analysis import submit_analysis

        return submit_analysis(workspace, jobs, body, operation_key=key(idempotency_key))

    @router.get("/analysis", response_model=list[AnalysisView])
    def analyses():
        from .services.analysis import list_analyses

        return list_analyses(workspace)

    @router.get("/analysis/{analysis_id}", response_model=AnalysisView)
    def analysis(analysis_id: str):
        from .services.analysis import read_analysis

        return read_analysis(workspace, analysis_id)

    @router.post("/reports", response_model=JobView)
    def report(body: ReportRequest, idempotency_key: str | None = Header(default=None)):
        from .services.analysis import submit_report

        return submit_report(workspace, jobs, body, operation_key=key(idempotency_key))

    @router.get("/reports", response_model=list[ReportView])
    def reports():
        from .services.analysis import list_reports

        return list_reports(workspace)

    @router.get("/reports/{report_id}", response_model=ReportView)
    def read_report(report_id: str):
        return workspace.get("report", report_id)["data"]

    @router.get("/phenotyping/legacy-models", response_model=list[LegacyAlgorithmView])
    def legacy_models():
        from .services.legacy_models import catalog

        return catalog()

    @router.post("/phenotyping/legacy-models:run", response_model=JobView)
    def legacy_run(body: LegacyModelRequest, idempotency_key: str | None = Header(default=None)):
        from .services.legacy_models import submit

        return submit(workspace, jobs, plots, body, operation_key=key(idempotency_key))

    @router.post("/raster-regressions", response_model=JobView)
    def raster_regression(
        body: RasterRegressionRequest, idempotency_key: str | None = Header(default=None),
    ):
        from .services.raster_regression import submit_regression

        if body.samples and body.samples.kind == "csv" and access is not None:
            access.selected(body.samples.csv_path)
        return submit_regression(workspace, jobs, plots, body, operation_key=key(idempotency_key))

    @router.get("/raster-regressions", response_model=list[RasterRegressionView])
    def raster_regressions():
        from .services.raster_regression import list_regressions

        return list_regressions(workspace)

    @router.get("/raster-regressions/{regression_id}", response_model=RasterRegressionView)
    def read_raster_regression(regression_id: str):
        return workspace.get("raster_regression", regression_id)["data"]

    @router.post("/pointcloud/traits", response_model=JobView)
    def pointcloud_traits(
        body: PointCloudRequest, idempotency_key: str | None = Header(default=None),
    ):
        from .services.pointcloud import submit_pointcloud

        return submit_pointcloud(workspace, jobs, body, operation_key=key(idempotency_key))

    @router.get("/pointcloud/inputs/{dataset_id}", response_model=PointCloudInputView)
    def pointcloud_input(dataset_id: str):
        from .services.pointcloud import inspect_pointcloud

        return inspect_pointcloud(workspace, dataset_id)

    @router.get("/pointcloud/traits", response_model=list[PointCloudResult])
    def pointcloud_results(observation_id: str | None = None):
        from .services.pointcloud import list_pointcloud_results

        return list_pointcloud_results(workspace, observation_id)

    @router.get("/pointcloud/traits/{result_id}", response_model=PointCloudResult)
    def pointcloud_result(result_id: str):
        return workspace.get("pointcloud_result", result_id)["data"]

    return router
