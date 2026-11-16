"""Shared import submission and non-destructive metadata creation."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from .. import schemas as s
from ..core import UserError
from ..db import Workspace


def ensure_experiment(ws: Workspace, body: s.ExperimentInput) -> dict:
    with ws.lock:
        matches = [row for row in ws.list("experiment") if
                   (row["code"] == body.code if body.code else row["name"] == body.name)]
        if len(matches) > 1:
            raise UserError("实验名称不唯一，请指定实验编码", "ambiguous_experiment", 409)
        if matches:
            if s.ExperimentInput.model_validate(matches[0]["data"]).crop != body.crop:
                raise UserError("已有实验的作物类型不匹配", "experiment_crop_mismatch", 409)
            return matches[0]
        return ws.add("experiment", body.model_dump(exclude_unset=True), ws.list("project")[0]["id"])


def ensure_observation(ws: Workspace, experiment_id: str, observed_on: date,
                       sensor_profile_id: str, name: str | None = None) -> dict:
    with ws.lock:
        ws.get("experiment", experiment_id)
        ws.get("sensor", sensor_profile_id)
        matches = [row for row in ws.list("observation", experiment_id) if
                   datetime.fromisoformat(row["data"]["observed_at"].replace("Z", "+00:00")).date()
                   == observed_on]
        if len(matches) > 1:
            raise UserError("当天已有多次观测，请明确目标观测", "ambiguous_observation", 409)
        if matches:
            if matches[0]["data"]["sensor_profile_id"] != sensor_profile_id:
                raise UserError("当天观测的传感器不匹配", "observation_sensor_mismatch", 409)
            return matches[0]
        body = s.ObservationInput(experiment_id=experiment_id, name=name or observed_on.isoformat(),
                                  observed_at=observed_on.isoformat(), sensor_profile_id=sensor_profile_id)
        return ws.add("observation", body.model_dump(), experiment_id)


def submit_import(ws, jobs, body: s.ImportInput, *, operation_key: str | None = None,
                  owner_run_id: str | None = None, data_role: str | None = None,
                  source_group: str | None = None) -> dict:
    """Caller authorizes the source path; all adapters use the same Job/publication pipeline."""
    with ws.lock:
        observation = ws.get("observation", body.observation_id)
        sensor = ws.get("sensor", observation["data"]["sensor_profile_id"])
        source = Path(body.path).resolve()
        if not source.is_file():
            raise UserError("所选文件不存在", "input_missing")
        if data_role and body.kind != "raster":
            raise UserError("影像角色仅适用于栅格数据", "invalid_import_role")
        params = body.model_dump() | {"path": str(source), "sensor_bands": sensor["data"]["bands"]}
        if data_role:
            params.update(data_role=data_role, source_group=source_group)
            # A DSM/mask must never inherit the observation's RGB band semantics.
            if data_role != "rgb":
                params["sensor_bands"] = []
        stat = source.stat()
        params["source_signature"] = {"path": str(source), "size": stat.st_size,
                                      "mtime_ns": stat.st_mtime_ns}
        if owner_run_id:
            for job in jobs.list():
                previous = job.get("params", {})
                if (job["type"] == "import" and job["state"] in {"queued", "running", "succeeded"}
                    and previous.get("observation_id") == body.observation_id
                    and previous.get("source_signature") == params["source_signature"]
                    and previous.get("data_role") == data_role
                    and previous.get("source_group") == source_group):
                    return job
        return jobs.submit("import", "导入数据", params, operation_key=operation_key,
                           owner_run_id=owner_run_id)
