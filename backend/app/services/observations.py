from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..db import Plot, Workspace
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


def observation_summary(
    workspace: Workspace, observation_id: str, offset: int = 0, limit: int = 50,
) -> ObservationSummary:
    record = Record.model_validate(workspace.get("observation", observation_id))
    datasets = workspace.list("dataset", observation_id)
    sensor_id = getattr(record.data, "sensor_profile_id", None)
    sensor = workspace.get("sensor", sensor_id) if sensor_id else None
    page = datasets[offset:offset + min(max(limit, 1), 100)]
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
        ) for item in page], dataset_count=len(datasets),
        next_offset=offset + len(page) if offset + len(page) < len(datasets) else None,
    )


def bounded_metadata(metadata: dict) -> dict:
    """Project only bounded scalar/header metadata, never crop indexes or pixel arrays."""
    keys = {
        "width", "height", "count", "dtype", "nodata", "resolution", "pixel_size",
        "driver", "crs", "unit", "row_count", "plot_count", "source_dataset_id",
        "data_role", "vertical_unit", "vertical_datum",
    }
    result = {
        key: value for key, value in metadata.items()
        if key in keys and (value is None or isinstance(value, (str, int, float, bool)))
    }
    for key in ("bands", "band_names", "band_descriptions", "resolution", "pixel_size"):
        value = metadata.get(key)
        if isinstance(value, list):
            result[key] = [
                item[:200] if isinstance(item, str) else item
                for item in value[:32] if item is None or isinstance(item, (str, int, float, bool))
            ]
    return result
