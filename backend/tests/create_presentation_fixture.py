"""Create a tiny synthetic workspace exclusively for presentation E2E tests."""
import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import rasterio
from conftest import wait_job
from fastapi.testclient import TestClient
from rasterio.transform import from_origin
from shapely.geometry import box
from test_presentation import compound_wkt

from app.api import create_app
from app.capabilities.context import AgentDependencies
from app.capabilities.importing import import_tools
from app.core import Settings
from app.plots import Plots
from app.schemas import ExperimentInput, ImportInput
from app.services.importing import ensure_experiment, ensure_observation, submit_import


def main():
    directory = Path(sys.argv[1])
    directory.mkdir(parents=True, exist_ok=True)
    settings = directory / "settings"
    project = directory / "中文 测试项目"
    source = directory / "中文 小区.shp"
    crs = compound_wkt()
    gpd.GeoDataFrame({"id": [1]}, geometry=[box(500020, 3299970, 500030, 3299980)],
                      crs=crs).to_file(source)
    app = create_app("fixture-token", "fixture-desktop", Settings(settings))
    result = {"settings": str(settings), "project": str(project), "observations": []}
    with TestClient(app, headers={"Authorization": "Bearer fixture-token"}) as client:
        app.state.access.grant(str(project))
        client.post("/api/v1/workspace/create", json={"path": str(project), "name": "显示回归项目",
                    "region_code": "320902"}).raise_for_status()
        ws = app.state.workspace
        experiment = ensure_experiment(ws, ExperimentInput(name="三期显示回归", crop="小麦"))
        sensor = ws.list("sensor")[0]["id"]
        result["experiment"] = experiment["id"]
        context_test = "--workflow-context" in sys.argv
        corrections_test = "--corrections" in sys.argv
        classic_result_test = "--classic-result" in sys.argv
        dates = [date(2025, 3, 20), date(2025, 4, 2), date(2025, 5, 10)]
        if classic_result_test:
            dates = dates[:1]
        elif context_test or corrections_test:
            dates = dates[:2]
        for index, observed_on in enumerate(dates):
            obs = ensure_observation(ws, experiment["id"], observed_on, sensor)
            roles = ["rgb"] if context_test or classic_result_test or corrections_test else ["dsm", "rgb"] if index == 1 else ["rgb", "dsm"]
            if corrections_test and index == 0:
                roles = ["dsm", "rgb"]
            images = {}
            for role in roles:
                path = directory / f"{observed_on}-{role}.tif"
                count = 3 if role == "rgb" else 1
                values = np.full((count, 512, 512), 128, dtype=np.uint8)
                if role == "rgb":
                    values[0] = 45
                    values[1] = 180
                    values[2] = 65
                if corrections_test and role == "rgb":
                    # Repeatable high-contrast landmarks, translated in the second observation.
                    rng = np.random.default_rng(753)
                    for _ in range(500):
                        x, y = rng.integers(15, 477, size=2)
                        w, h = rng.integers(3, 22, size=2)
                        values[:, y:y+h, x:x+w] = rng.integers(0, 256, size=(3, 1, 1))
                    if index:
                        values = np.roll(values, shift=(3, -5), axis=(1, 2))
                with rasterio.open(path, "w", driver="GTiff", width=512, height=512, count=count,
                                   dtype="uint8", crs=crs,
                                   transform=from_origin(500000, 3300000, .1, .1)) as dst:
                    dst.write(values)
                job = submit_import(ws, app.state.jobs, ImportInput(path=str(path), observation_id=obs["id"]),
                                    data_role=role)
                finished = wait_job(client, job["id"])
                assert finished["state"] == "succeeded", finished
                images[role] = finished["result"]["dataset_id"]
            job = app.state.jobs.submit("vector_import", "测试小区", {"path": str(source),
                    "observation_id": obs["id"], "retain_source": True})
            assert wait_job(client, job["id"])["state"] == "succeeded"
            ctx = SimpleNamespace(deps=AgentDependencies(ws, "fixture", None, lambda: None, plots=Plots(ws)),
                                  run_id="fixture")
            import_tools().tools["save_imported_plot_mask"].function(ctx, job["id"], "测试田块")
            if context_test:
                label = ("甲", "乙")[index]
                table = directory / f"{label}期设计表.csv"
                table.write_text(f"材料\n{label}期材料\n", encoding="utf-8-sig")
                job = submit_import(ws, app.state.jobs, ImportInput(
                    path=str(table), observation_id=obs["id"], kind="table",
                ))
                finished = wait_job(client, job["id"])
                assert finished["state"] == "succeeded", finished
                images["table"] = finished["result"]["dataset_ids"][0]
            result["observations"].append({"id": obs["id"], "date": observed_on.isoformat(), **images})
        if classic_result_test:
            target = result["observations"][0]
            submitted = client.post("/api/v1/phenotyping/measurements", json={
                "observation_id": target["id"], "dataset_id": target["rgb"],
                "name": "小麦覆盖度与 ExG",
            })
            submitted.raise_for_status()
            job_id = submitted.json()["id"]
            finished = wait_job(client, job_id)
            assert finished["state"] == "succeeded", finished
            saved = client.post("/api/v1/workflow/result-set", json={
                "experiment_id": experiment["id"], "job_ids": [job_id],
            })
            saved.raise_for_status()
            result["result_set"] = saved.json()["id"]
        if "--classic-startup" in sys.argv:
            target = result["observations"][0]
            client.put("/api/v1/settings", json={"layout": {"version": 2}}).raise_for_status()
            client.put("/api/v1/view-state", json={
                "observation_id": target["id"], "dataset_id": target["rgb"],
            }).raise_for_status()
            plots = client.get("/api/v1/plots", params={"observation_id": target["id"]})
            plots.raise_for_status()
            collection = plots.json()
            collection.pop("warnings", None)
            collection["features"] = []
            client.put(f"/api/v1/drafts/{target['id']}", json={"collection": collection}).raise_for_status()
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
