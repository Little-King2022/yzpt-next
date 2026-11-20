from fastapi import APIRouter, Header, Response

from .analysis.schemas import AnalysisRequest
from .core import UserError
from .services import plot_comparison, selection, trial_design, workflow_results
from .services.analysis import analysis_readiness
from .workflow_models import (
    BatchRequest,
    ComparisonRequest,
    DecisionRequest,
    LayoutRequest,
    PairingRequest,
    ReadinessItem,
    ResultSetRequest,
    ResultSetSummary,
    ReviewRequest,
    SelectionRequest,
    TableMapping,
    VersionedView,
)


def workflow_router(workspace, jobs, plots) -> APIRouter:
    router = APIRouter(prefix="/workflow")

    def key(value: str) -> str:
        if not value.strip() or len(value) > 120:
            raise UserError("批次操作编号无效", "invalid_operation_key")
        return "classic:" + value

    @router.get("/experiments/{experiment_id}")
    def records(experiment_id: str) -> dict[str, list[VersionedView]]:
        with workspace.lock:
            workspace.get("experiment", experiment_id)
            output = {}
            for kind in ("trial_layout", "trial_assignment", "plot_comparison", "boundary_review",
                         "measurement_batch", "phenotype_result_set", "field_book", "field_pairing",
                         "selection_set"):
                output[kind] = [VersionedView(id=row["id"], created_at=row["created_at"], data={
                    field: row["data"][field] for field in ("name", "counts", "reference_id", "retry_of",
                                                             "comparison_id", "decision", "n", "source")
                    if field in row["data"]
                }) for row in reversed(workspace.list(kind, experiment_id))]
            return output

    @router.post("/layout/preview")
    def layout_preview(body: LayoutRequest) -> dict:
        return trial_design.trial_layout(workspace, body)

    @router.post("/layout")
    def layout_save(body: LayoutRequest) -> VersionedView:
        return trial_design.trial_layout(workspace, body, commit=True)

    @router.get("/layout/{identifier}")
    def layout_read(identifier: str) -> VersionedView:
        return trial_design.version_view(workspace.get("trial_layout", identifier))

    @router.get("/design/materials")
    def materials(experiment_id: str) -> list[dict]:
        with workspace.lock:
            workspace.get("experiment", experiment_id)
            version = trial_design.latest(workspace, "trial_assignment", experiment_id)
            if not version:
                return []
            grouped = {}
            for row in version["data"]["records"]:
                material_id = row["material_id"]
                material = grouped.setdefault(material_id, {
                    "id": material_id, "name": row.get("material_name") or row["raw"]["material_id"],
                    "external_id": row["raw"]["material_id"], "check": False,
                })
                material["check"] |= row.get("entry_role") == "check"
            return sorted(grouped.values(), key=lambda row: (row["name"], row["external_id"]))

    @router.post("/design/preview")
    def design_preview(body: TableMapping) -> dict:
        return trial_design.map_trial_table(workspace, body, "trial_assignment")

    @router.post("/design")
    def design_save(body: TableMapping) -> VersionedView:
        return trial_design.map_trial_table(workspace, body, "trial_assignment", commit=True)

    @router.get("/design/material/{identifier}")
    def material(identifier: str, experiment_id: str) -> VersionedView:
        from .agent.references import resolve_trial_reference

        with workspace.lock:
            reference = resolve_trial_reference(workspace, "material", identifier, experiment_id)
            version = trial_design.latest(workspace, "trial_assignment", experiment_id)
            assert version
            return trial_design.version_view(version) | {"data": {
                "name": reference.label, "records": [row for row in version["data"]["records"]
                                                     if row["material_id"] == identifier],
            }}

    @router.post("/field-book/preview")
    def field_preview(body: TableMapping) -> dict:
        return trial_design.map_trial_table(workspace, body, "field_book")

    @router.post("/field-book")
    def field_save(body: TableMapping) -> VersionedView:
        return trial_design.map_trial_table(workspace, body, "field_book", commit=True)

    @router.post("/field-pairing")
    def field_pairing(body: PairingRequest) -> VersionedView:
        return selection.field_pairing(workspace, body)

    @router.post("/comparison")
    def compare(body: ComparisonRequest) -> VersionedView:
        return plot_comparison.prepare_comparison(workspace, body)

    @router.get("/comparison/{identifier}")
    def comparison(identifier: str) -> VersionedView:
        return trial_design.version_view(workspace.get("plot_comparison", identifier))

    @router.get("/comparison/{identifier}/image/{index}", response_class=Response)
    def comparison_image(identifier: str, index: int) -> Response:
        return Response(plot_comparison.plot_preview(workspace, identifier, index), media_type="image/png")

    @router.post("/comparison/{identifier}/review")
    def boundary_review(identifier: str, body: ReviewRequest) -> VersionedView:
        return plot_comparison.review_comparison(workspace, identifier, body, "human")

    @router.post("/batch/preflight")
    def preflight(body: BatchRequest) -> list[ReadinessItem]:
        with workspace.lock:
            return workflow_results.batch_preflight(workspace, plots, body)[0]

    @router.post("/batch")
    def batch(body: BatchRequest, idempotency_key: str = Header()) -> VersionedView:
        return workflow_results.submit_batch(workspace, jobs, plots, body, key=key(idempotency_key))

    @router.get("/batch/{identifier}")
    def read_batch(identifier: str) -> VersionedView:
        with workspace.lock:
            return workflow_results.read_batch(workspace, identifier)

    @router.post("/batch/{identifier}/resume")
    def resume(identifier: str) -> VersionedView:
        return workflow_results.resume_batch(workspace, jobs, identifier)

    @router.post("/batch/{identifier}/retry")
    def retry(identifier: str, idempotency_key: str = Header()) -> VersionedView:
        return workflow_results.retry_batch(workspace, jobs, plots, identifier, key=key(idempotency_key))

    @router.get("/matrix")
    def matrix(experiment_id: str) -> list[dict]:
        return workflow_results.result_matrix(workspace, experiment_id)

    @router.post("/review/{measurement_id}")
    def review(measurement_id: str, body: ReviewRequest) -> VersionedView:
        return workflow_results.save_review(workspace, measurement_id, body, "human")

    @router.post("/result-set")
    def result_set(body: ResultSetRequest) -> VersionedView:
        return workflow_results.create_result_set(workspace, body)

    @router.get("/result-set/{identifier}")
    def read_result_set(identifier: str) -> ResultSetSummary:
        return workflow_results.result_set_summary(workspace, identifier)

    @router.post("/analysis/preflight")
    def analysis_preflight(body: AnalysisRequest) -> dict:
        return analysis_readiness(workspace, body)

    @router.post("/selection")
    def select(body: SelectionRequest) -> VersionedView:
        saved = selection.build_selection(workspace, body)
        data = saved["data"]
        return saved | {"data": {"name": data["name"], "scope": data["scope"],
                                 "total": len(data["entries"]), "changes": data["changes"]}}

    @router.get("/selection/{identifier}")
    def read_selection(identifier: str, offset: int = 0, limit: int = 50) -> VersionedView:
        with workspace.lock:
            row = trial_design.version_view(workspace.get("selection_set", identifier))
            offset, limit = max(offset, 0), min(100, max(1, limit))
            entries = row["data"]["entries"]
            subset = entries[offset:offset + limit]
            decisions = selection.selection_revisions(workspace, identifier)
            return row | {"data": {field: value for field, value in row["data"].items()
                                   if field not in {"entries", "snapshot"}}
                          | {"entries": subset, "total": len(entries),
                             "decisions": {entry["id"]: decisions[entry["id"]] for entry in subset
                                           if entry["id"] in decisions}}}

    @router.post("/selection/{identifier}/decision")
    def decision(identifier: str, body: DecisionRequest) -> VersionedView:
        return selection.save_decision(workspace, identifier, body, "human")

    return router
