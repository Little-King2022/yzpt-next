"""Fresh bounded project facts, including cross-observation plot identity."""

from __future__ import annotations

from sqlalchemy import func, select

from ..core import UserError
from ..db import Entity, Plot, Workspace
from .observations import list_observations, saved_plot_counts
from .ordering import sort_experiments


def project_facts(ws: Workspace, observation_id: str | None, experiment_id: str | None = None, *,
                  allow_missing_binding: bool = False) -> dict:
    project = ws.list("project")[0]
    experiments, observations = sort_experiments(ws.list("experiment")), list_observations(ws)
    observation = next((item for item in observations if item["id"] == observation_id), None)
    if observation:
        experiment_id = observation["parent_id"]
    experiment = next((item for item in experiments if item["id"] == experiment_id), None)
    missing_binding = {kind: identifier for kind, identifier, row in (
        ("observation_id", observation_id, observation), ("experiment_id", experiment_id, experiment),
    ) if identifier and row is None}
    if missing_binding and not allow_missing_binding:
        raise UserError("记录不存在或已删除", "not_found", 404)
    parents = {item["id"]: item["parent_id"] for item in observations}
    counts = {key: value for key, value in saved_plot_counts(ws).items() if key in parents}
    with ws.session() as session:
        identity = select(Entity.parent_id.label("experiment_id"), Plot.plot_code).join(
            Entity, Entity.id == Plot.observation_id,
        ).where(Entity.kind == "observation", Entity.deleted_at.is_(None)).distinct().subquery()
        identities = dict(session.execute(select(identity.c.experiment_id, func.count()).group_by(identity.c.experiment_id)).all())
    current_observations = [item for item in observations if item["parent_id"] == experiment_id]
    datasets = ws.list("dataset", observation_id) if observation else []
    def ref(item: dict | None) -> dict | None:
        return {key: item[key] for key in ("id", "name", "code", "parent_id", "updated_at")} if item else None
    return {
        "project": ref(project), "current_experiment": ref(experiment),
        "current_observation": ref(observation),
        **({"missing_binding": missing_binding} if missing_binding else {}),
        "experiment_count": len(experiments),
        "experiments": [ref(item) for item in experiments[:50]],
        "experiments_truncated": len(experiments) > 50,
        "project_observation_count": len(observations),
        "experiment_observation_count": len(current_observations) if experiment else None,
        "observations": [{**ref(item), "observed_at": item["data"].get("observed_at"),
                          "plot_revision": item["data"].get("plot_revision", 0),
                          "plot_record_count": counts.get(item["id"], 0)}
                         for item in (current_observations if experiment_id else observations)[:50]],
        "observations_truncated": len(current_observations if experiment_id else observations) > 50,
        "observation_dataset_count": len(datasets) if observation else None,
        "observation_image_count": sum(item["data"].get("kind") == "raster" for item in datasets) if observation else None,
        "datasets": [{**ref(item), "kind": item["data"].get("kind"),
                      "crs": item["data"].get("crs")} for item in datasets[:50]],
        "datasets_truncated": len(datasets) > 50,
        "observation_plot_count": counts.get(observation_id, 0) if observation else None,
        "project_plot_record_count": sum(counts.values()),
        "project_distinct_plot_code_count": sum(identities.values()),
        "experiment_distinct_plot_code_count": identities.get(experiment_id, 0) if experiment else None,
        "plot_identity_key": ["experiment_id", "plot_code"],
    }
