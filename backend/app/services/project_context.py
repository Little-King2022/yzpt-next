"""Fresh bounded project facts, including cross-observation plot identity."""

from __future__ import annotations

from sqlalchemy import func, select

from ..db import Entity, Plot, Workspace
from .observations import saved_plot_counts


def project_facts(ws: Workspace, observation_id: str | None, experiment_id: str | None = None) -> dict:
    project = ws.list("project")[0]
    experiments, observations = ws.list("experiment"), ws.list("observation")
    observation = ws.get("observation", observation_id) if observation_id else None
    if observation:
        experiment_id = observation["parent_id"]
    experiment = ws.get("experiment", experiment_id) if experiment_id else None
    parents = {item["id"]: item["parent_id"] for item in observations}
    counts = {key: value for key, value in saved_plot_counts(ws).items() if key in parents}
    with ws.session() as session:
        identity = select(Entity.parent_id.label("experiment_id"), Plot.plot_code).join(
            Entity, Entity.id == Plot.observation_id,
        ).where(Entity.kind == "observation", Entity.deleted_at.is_(None)).distinct().subquery()
        identities = dict(session.execute(select(identity.c.experiment_id, func.count()).group_by(identity.c.experiment_id)).all())
    current_observations = [item for item in observations if item["parent_id"] == experiment_id]
    datasets = ws.list("dataset", observation_id) if observation_id else []
    def ref(item: dict | None) -> dict | None:
        return {key: item[key] for key in ("id", "name", "code", "parent_id", "updated_at")} if item else None
    return {
        "project": ref(project), "current_experiment": ref(experiment),
        "current_observation": ref(observation),
        "experiment_count": len(experiments),
        "experiments": [ref(item) for item in experiments[:50]],
        "experiments_truncated": len(experiments) > 50,
        "project_observation_count": len(observations),
        "experiment_observation_count": len(current_observations) if experiment_id else None,
        "observations": [{**ref(item), "observed_at": item["data"].get("observed_at"),
                          "plot_revision": item["data"].get("plot_revision", 0),
                          "plot_record_count": counts.get(item["id"], 0)}
                         for item in (current_observations if experiment_id else observations)[:50]],
        "observations_truncated": len(current_observations if experiment_id else observations) > 50,
        "observation_dataset_count": len(datasets) if observation_id else None,
        "observation_image_count": sum(item["data"].get("kind") == "raster" for item in datasets) if observation_id else None,
        "datasets": [{**ref(item), "kind": item["data"].get("kind"),
                      "crs": item["data"].get("crs")} for item in datasets[:50]],
        "datasets_truncated": len(datasets) > 50,
        "observation_plot_count": counts.get(observation_id, 0) if observation_id else None,
        "project_plot_record_count": sum(counts.values()),
        "project_distinct_plot_code_count": sum(identities.values()),
        "experiment_distinct_plot_code_count": identities.get(experiment_id, 0) if experiment_id else None,
        "plot_identity_key": ["experiment_id", "plot_code"],
    }
