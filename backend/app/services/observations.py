from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import func, literal_column, select

from ..db import Entity, Plot, Workspace
from ..schemas import Record


class DatasetSummary(BaseModel):
    id: str
    name: str
    kind: str
    revision: str
    crs: str = ""
    bbox: list[float] = Field(default_factory=list)
    size_bytes: int = 0
    metadata: dict = Field(default_factory=dict)
    content_sha256: str | None = None


class ObservationSummary(BaseModel):
    id: str
    name: str
    experiment_id: str
    revision: str
    observed_at: str = ""
    datasets: list[DatasetSummary] = Field(default_factory=list)
    dataset_count: int = 0
    next_offset: int | None = None
    plot_revision: int = 0
    plot_count: int = Field(default=0, description="Saved digital plot records in this observation; excludes drafts, candidates and raster crop files.")
    sensor_profile_id: str | None = None
    sensor_revision: str | None = None
    bands: list[dict] = Field(default_factory=list)


def list_observations(workspace: Workspace, experiment_id: str | None = None) -> list[dict]:
    """Observations in explorer display order, grouped by experiment order when unfiltered."""
    from .ordering import sort_experiments, sort_observations

    records = sort_observations(workspace.list("observation", experiment_id))
    if experiment_id:
        return records
    rank = {item["id"]: index
            for index, item in enumerate(sort_experiments(workspace.list("experiment")))}
    return sorted(records, key=lambda item: rank.get(item["parent_id"], len(rank)))


def saved_plot_counts(workspace: Workspace) -> dict[str, int]:
    """Count authoritative plot rows without loading geometries or crop metadata."""
    with workspace.session() as session:
        return dict(session.execute(
            select(Plot.observation_id, func.count()).group_by(Plot.observation_id),
        ).all())


def _observation_datasets(observation_id: str):
    return select(Entity).where(
        Entity.kind == "dataset", Entity.parent_id == observation_id, Entity.deleted_at.is_(None),
    ).order_by(Entity.created_at, literal_column("entity.rowid"))


def observation_dataset_revisions(workspace: Workspace, observation_id: str, offset: int = 0) -> dict[str, str]:
    """Read only record identities and versions when freezing or verifying a run's input scope."""
    query = _observation_datasets(observation_id).with_only_columns(Entity.id, Entity.updated_at)
    with workspace.session() as session:
        return dict(session.execute(query.offset(offset)).all())


def observation_summary(
    workspace: Workspace, observation_id: str, offset: int = 0, limit: int = 50,
) -> ObservationSummary:
    record = Record.model_validate(workspace.get("observation", observation_id))
    query = _observation_datasets(observation_id)
    with workspace.session() as session:
        dataset_count = session.scalar(query.order_by(None).with_only_columns(func.count(), maintain_column_froms=True))
        page = [workspace.serialize(row) for row in session.scalars(query.offset(offset).limit(min(max(limit, 1), 100)))]
    sensor_id = getattr(record.data, "sensor_profile_id", None)
    sensor = workspace.get("sensor", sensor_id) if sensor_id else None
    return ObservationSummary(
        id=record.id, name=record.name, experiment_id=record.parent_id or "",
        revision=record.updated_at, observed_at=record.data.observed_at,
        plot_revision=getattr(record.data, "plot_revision", 0),
        plot_count=saved_plot_counts(workspace).get(observation_id, 0),
        sensor_profile_id=sensor_id, sensor_revision=sensor["updated_at"] if sensor else None,
        bands=[{key: value for key, value in band.items()
                if key in {"index", "name", "role", "center_nm", "bandwidth_nm"}}
               for band in (sensor["data"].get("bands", []) if sensor else [])[:32]],
        datasets=[DatasetSummary(
            id=item["id"], name=item["name"], kind=item["data"].get("kind", ""),
            revision=item["updated_at"], crs=item["data"].get("crs", ""),
            bbox=item["data"].get("bbox", []), size_bytes=item["data"].get("size_bytes", 0),
            metadata=bounded_metadata(item["data"].get("meta", {})),
            content_sha256=item["data"].get("sha256"),
        ) for item in page], dataset_count=dataset_count,
        next_offset=offset + len(page) if offset + len(page) < dataset_count else None,
    )


def bounded_metadata(metadata: dict) -> dict:
    """Project only bounded scalar/header metadata, never crop indexes or pixel arrays."""
    keys = {
        "width", "height", "count", "dtype", "nodata", "resolution", "pixel_size",
        "driver", "crs", "unit", "row_count", "plot_count", "source_dataset_id",
        "data_role", "vertical_unit", "vertical_datum", "physical_quantity",
    }
    result = {
        key: value for key, value in metadata.items()
        if key in keys and (value is None or isinstance(value, (str, int, float, bool)))
    }
    for key in ("bands", "band_names", "band_descriptions", "resolution", "pixel_size"):
        value = metadata.get(key)
        if not isinstance(value, list):
            continue
        projected = []
        for item in value[:32]:
            if key == "bands" and isinstance(item, dict):
                band = {name: val[:200] if isinstance(val, str) else val
                        for name, val in item.items()
                        if name in {"index", "name", "role", "center_nm", "bandwidth_nm"}
                        and (val is None or isinstance(val, (int, float, str, bool)))}
                if band:
                    projected.append(band)
            elif item is None or isinstance(item, (int, float, str, bool)):
                projected.append(item[:200] if isinstance(item, str) else item)
        result[key] = projected
    return result
