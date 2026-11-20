"""Read-only routing from stable entity IDs to the shared desktop workbench."""

from typing import Literal

from pydantic import BaseModel, Field

from ..agent.references import EntityReference, resolve_references, resolve_trial_reference
from ..core import UserError
from ..db import Entity, Workspace
from ..phenotyping.identity import measurement_identity
from ..phenotyping.schemas import MeasurementView
from ..schemas import PlotCollection

EntityType = Literal[
    "experiment", "observation", "dataset", "plot", "field", "job", "measurement",
    "measurement_job", "analysis", "report", "recipe", "pointcloud_result", "raster_regression",
    "selection_set", "plot_comparison", "measurement_batch", "phenotype_result_set", "trial_plot", "material",
]


class EntityTarget(BaseModel):
    workspace_id: str
    page: Literal["overview", "map", "table", "tasks", "phenotyping"]
    experiment_id: str | None = None
    observation_id: str | None = None
    dataset_id: str | None = None
    plot_id: str | None = None
    field_id: str | None = None
    job_id: str | None = None
    phenotype_tab: Literal[
        "measure", "results", "analysis", "pointcloud", "rasterRegression", "trialDesign", "workflowQc", "selection",
    ] | None = None
    result_id: str | None = None
    report_id: str | None = None
    source_unavailable: bool = False
    measurements: list[MeasurementView] = Field(default_factory=list)
    plot_snapshot: PlotCollection | None = None
    files: list[str] = Field(default_factory=list)


class ProjectLocation(BaseModel):
    path: str


def resolve_entity(ws: Workspace, kind: EntityType, identifier: str,
                   workspace_id: str | None = None, experiment_id: str | None = None) -> EntityTarget:
    with ws.lock:
        project = ws.list("project")[0]
        if workspace_id and project["id"] != workspace_id:
            raise UserError("目标属于其他项目，请先打开该项目", "wrong_workspace", 409)
        return _resolve(ws, kind, identifier, project["id"], experiment_id)


def _resolve(ws: Workspace, kind: EntityType, identifier: str, project: str,
             experiment_id: str | None = None) -> EntityTarget:
    target = EntityTarget(workspace_id=project, page="phenotyping")
    if kind == "plot":
        reference = resolve_references(ws, [EntityReference(type="plot", id=identifier)])[0]
        target.page, target.plot_id = "map", identifier
        target.observation_id = reference["parent_id"]
    elif kind == "experiment":
        ws.get(kind, identifier)
        target.page, target.experiment_id = "overview", identifier
    elif kind == "observation":
        ws.get(kind, identifier)
        target.page, target.observation_id = "map", identifier
    elif kind in {"dataset", "field"}:
        row = ws.get(kind, identifier)
        target.observation_id = row["parent_id"]
        target.page = "map"
        if kind == "dataset":
            target.dataset_id = identifier
            if row["data"].get("kind") == "table":
                target.page = "table"
        else:
            target.field_id = identifier
    elif kind == "job":
        ws.get(kind, identifier)
        target.page, target.job_id = "tasks", identifier
    elif kind in {"measurement", "measurement_job"}:
        if kind == "measurement":
            # Observation deletion retires its live rows. Published evidence remains reachable.
            with ws.session() as session:
                stored = session.get(Entity, identifier)
                if not stored or stored.kind != "trait_measurement":
                    raise UserError("测量记录不存在", "measurement_missing", 404)
                row = stored.data
            job = ws.get("job", row["job_id"])["data"]
            if job["state"] != "succeeded":
                raise UserError("该作业尚未发布测量记录", "measurement_missing", 404)
            target.measurements = [MeasurementView.model_validate(row | measurement_identity(row))]
            target.observation_id = row["observation_id"]
            snapshot = job.get("params", {}).get("_plots")
            if isinstance(snapshot, dict):
                features = [feature for feature in snapshot.get("features", [])
                            if str(feature.get("id")) == row["plot_id"]]
                if features:
                    target.plot_snapshot = PlotCollection.model_validate(
                        snapshot | {"features": features},
                    )
            try:
                ws.get("dataset", row["dataset_id"])
            except UserError as error:
                if error.status != 404:
                    raise
                target.source_unavailable = True
        else:
            job = ws.get("job", identifier)["data"]
            observation = job["params"].get("observation_id")
            if job["state"] != "succeeded" or not (job.get("result") or {}).get("measurement_ids"):
                raise UserError("该作业没有已发布的表型测量", "measurement_missing", 404)
            target.observation_id = observation
            # Keep the response bounded. The results panel reads the complete Job via its filter.
            target.result_id = identifier
            if not observation:
                raise UserError("作业缺少来源观测", "missing_observation", 404)
        target.phenotype_tab = "results"
        target.files = (job.get("result") or {}).get("files", [])
    elif kind in {"trial_plot", "material"}:
        try:
            reference = resolve_trial_reference(ws, kind, identifier, experiment_id)
        except UserError as error:
            if error.status != 404 or not experiment_id:
                raise
            reference = resolve_trial_reference(ws, kind, identifier)
        target.experiment_id = reference.parent_id
        target.result_id = identifier
        target.phenotype_tab = "trialDesign"
    elif kind in {"selection_set", "plot_comparison", "measurement_batch", "phenotype_result_set"}:
        row = ws.get(kind, identifier)
        ws.get("experiment", row["parent_id"])
        target.experiment_id = row["parent_id"]
        target.result_id = identifier
        target.phenotype_tab = {"selection_set": "selection", "plot_comparison": "trialDesign",
                                "measurement_batch": "workflowQc", "phenotype_result_set": "workflowQc"}[kind]
    elif kind in {"analysis", "report", "recipe"}:
        entity = "phenotype_recipe" if kind == "recipe" else kind
        data = ws.get(entity, identifier)["data"]
        target.result_id = identifier
        target.phenotype_tab = "measure" if kind == "recipe" else "analysis"
        if kind == "report":
            target.report_id = identifier
            target.result_id = None
            related = {item["id"]: item["data"] for item in ws.list("analysis")}
            for analysis_id in data["analysis_ids"]:
                ids = related.get(analysis_id, {}).get("request", {}).get("observation_ids", [])
                if ids:
                    target.observation_id = ids[0]
                    break
            if not target.observation_id and data.get("selection_ids"):
                try:
                    selection = ws.get("selection_set", data["selection_ids"][0])
                    ws.get("experiment", selection["parent_id"])
                except UserError as error:
                    if error.status != 404:
                        raise
                    target.source_unavailable = True
                else:
                    target.experiment_id = selection["parent_id"]
                    target.result_id = selection["id"]
                    target.phenotype_tab = "selection"
        elif kind == "analysis":
            target.observation_id = data["request"]["observation_ids"][0]
        target.files = data.get("files", [])
    else:
        row = ws.get(kind, identifier)
        target.observation_id = row["parent_id"]
        target.result_id = identifier
        target.phenotype_tab = "pointcloud" if kind == "pointcloud_result" else "rasterRegression"
    if target.observation_id:
        if kind in {"measurement", "measurement_job", "analysis", "report"}:
            try:
                target.experiment_id = ws.get("observation", target.observation_id)["parent_id"]
            except UserError as error:
                if error.status != 404:
                    raise
                target.observation_id = None
                target.source_unavailable = True
        else:
            target.experiment_id = ws.get("observation", target.observation_id)["parent_id"]
    return target
