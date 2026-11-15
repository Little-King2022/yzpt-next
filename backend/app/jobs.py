from __future__ import annotations

import multiprocessing as mp
import os
import queue
import shutil
import threading
import time
from collections import deque
from pathlib import Path

from loguru import logger

from .core import UserError, inside, now, uid
from .db import Workspace
from .resources import job_cache_budget

IO_KINDS = {"import", "vector_import", "vector_export", "preprocess"}


def configure_worker_environment(kind: str, runtime: dict | None = None) -> None:
    if os.environ.get("GDAL_CACHEMAX") == os.environ.pop("YZPT_API_GDAL_CACHE", None):
        os.environ.pop("GDAL_CACHEMAX", None)
    if kind in IO_KINDS:
        if not runtime or not isinstance(runtime.get("gdal_cache_mb"), int):
            raise UserError("任务运行配置无效", "invalid_job_runtime")
        os.environ["GDAL_CACHEMAX"] = str(runtime["gdal_cache_mb"])


def worker(kind: str, root: str, params: dict, messages) -> None:
    configure_worker_environment(kind, params.get("_runtime"))
    parent = mp.parent_process()
    if parent is not None:

        def watch_parent() -> None:
            while parent.is_alive():
                time.sleep(0.5)
            os._exit(1)

        threading.Thread(target=watch_parent, daemon=True).start()

    def progress(value: float, message: str) -> None:
        messages.put(("progress", {"progress": value, "message": message}))

    try:
        if kind == "import":
            from .gis import import_data

            result = import_data(Path(root), params, progress)
        elif kind == "vector_import":
            from .gis import import_vector

            result = import_vector(params, progress)
        elif kind == "vector_export":
            from .gis import export_vector

            result = export_vector(Path(root), params, progress)
        elif kind == "preprocess":
            from .preprocess import run

            result = run(Path(root), params, progress)
        elif kind == "auto_label":
            from .autolabel import run

            result = run(Path(root), params, progress)
        else:
            raise UserError("任务类型无效", "unknown_job")
        messages.put(("result", result))
    except UserError as error:
        messages.put(("error", {"error_code": error.code, "message": error.title}))
    except BaseException:
        logger.exception("Job worker failed")
        messages.put(
            ("error", {"error_code": "worker_error", "message": "任务执行失败，请查看日志"})
        )


class Events:
    def __init__(self):
        self.items: deque = deque(maxlen=2000)
        self.sequence = 0
        self.lock = threading.Lock()

    def emit(self, event: str, data: dict) -> None:
        with self.lock:
            self.sequence += 1
            self.items.append({"id": self.sequence, "event": event, "data": data})

    def after(self, sequence: int) -> list:
        with self.lock:
            return [item for item in self.items if item["id"] > sequence]


class Jobs:
    def __init__(self, workspace: Workspace, events: Events):
        self.ws, self.events = workspace, events
        self.active: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.context = mp.get_context("spawn")
        self.cpu_slots = 2
        self.slots = threading.Semaphore(self.cpu_slots)
        self.gpu_slot = threading.Semaphore(1)

    def list(self) -> list[dict]:
        return [item["data"] for item in self.ws.list("job")]

    def require_idle(self) -> None:
        with self.lock:
            if self.active:
                raise UserError("项目仍有任务运行，请先取消或等待完成", "jobs_running", 409)

    def submit(self, kind: str, title: str, params: dict) -> dict:
        with self.ws.lock, self.lock:
            root = self.ws.require()
            identifier = uid()
            params = params | {"_job_id": identifier}
            data = {
                "id": identifier,
                "type": kind,
                "title": title,
                "state": "queued",
                "progress": 0.0,
                "message": "排队中",
                "params": params,
                "result": None,
                "error_code": None,
                "created_at": now(),
                "finished_at": None,
            }
            self.ws.add("job", data, identifier=identifier)
            control = {"cancel": threading.Event(), "process": None, "root": root}
            self.active[identifier] = control
            self.events.emit("job.created", data)
            threading.Thread(target=self._run, args=(identifier, control), daemon=True).start()
            return data

    def update(self, identifier: str, change: dict) -> dict:
        data = self.ws.update("job", identifier, change)["data"]
        self.events.emit(
            "job.finished"
            if data["state"] in ("succeeded", "failed", "cancelled")
            else "job.updated",
            data,
        )
        return data

    def _run(self, identifier: str, control: dict) -> None:
        messages = self.context.Queue()
        data = self.ws.get("job", identifier)["data"]
        gpu = data["params"].get("device") == "cuda:0"
        slot = self.gpu_slot if gpu else self.slots
        acquired = False
        try:
            while not control["cancel"].is_set():
                if slot.acquire(timeout=0.1):
                    acquired = True
                    break
            if not acquired:
                return
            if control["cancel"].is_set():
                return
            change = {"state": "running", "message": "运行中"}
            if data["type"] in IO_KINDS:
                budget = job_cache_budget(self.ws.settings.read(), self.cpu_slots)
                runtime = {
                    "gdal_cache_mb": budget["mb"],
                    "mode": budget["mode"],
                    "available_mb": budget["available_mb"],
                    "env_override": budget["env_override"],
                }
                data["params"] = data["params"] | {"_runtime": runtime}
                change.update(runtime=runtime, params=data["params"])
                logger.info("Job {} runtime {}", identifier, runtime)
            self.update(identifier, change)
            process = self.context.Process(
                target=worker,
                args=(data["type"], str(control["root"]), data["params"], messages),
                daemon=True,
            )
            control["process"] = process
            process.start()
            terminal = False
            while not control["cancel"].is_set():
                try:
                    kind, payload = messages.get(timeout=0.15)
                except queue.Empty:
                    if not process.is_alive():
                        # Allow the multiprocessing feeder a bounded drain interval.
                        try:
                            kind, payload = messages.get(timeout=0.3)
                        except queue.Empty:
                            self.update(
                                identifier,
                                {
                                    "state": "failed",
                                    "error_code": "worker_crashed",
                                    "message": "任务进程异常退出",
                                    "finished_at": now(),
                                },
                            )
                            terminal = True
                            break
                    else:
                        continue
                if kind == "progress":
                    self.update(identifier, payload)
                elif kind == "result":
                    if control["cancel"].is_set():
                        break
                    if data["type"] == "vector_export":
                        from .gis import publish_export

                        publish_export(control["root"], data["params"])
                    self._publish(identifier, control, data, payload)
                    self.update(
                        identifier,
                        {
                            "state": "failed" if payload.get("all_failed") else "succeeded",
                            "progress": 1,
                            "message": "全部处理失败" if payload.get("all_failed") else "已完成",
                            "result": payload,
                            "finished_at": now(),
                        },
                    )
                    terminal = True
                    break
                elif kind == "error":
                    self.update(identifier, payload | {"state": "failed", "finished_at": now()})
                    terminal = True
                    break
            if not terminal:
                self.update(
                    identifier, {"state": "cancelled", "message": "已取消", "finished_at": now()}
                )
        except UserError as error:
            self.update(
                identifier,
                {
                    "state": "cancelled" if error.code == "cancelled" else "failed",
                    "error_code": error.code,
                    "message": error.title,
                    "finished_at": now(),
                },
            )
        except Exception:
            logger.exception("Job supervision failed")
            self.update(
                identifier,
                {
                    "state": "failed",
                    "error_code": "supervisor_error",
                    "message": "任务执行失败，请查看日志",
                    "finished_at": now(),
                },
            )
        finally:
            process = control.get("process")
            if process is not None and process.pid:
                process.join(timeout=0.3)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=3)
                if process.is_alive():
                    process.kill()
                    process.join()
                process.close()
            current = self.ws.get("job", identifier)["data"]
            if current["state"] in ("running", "queued"):
                self.update(
                    identifier, {"state": "cancelled", "message": "已取消", "finished_at": now()}
                )
            if acquired:
                slot.release()
            messages.close()
            staging = inside(control["root"], f"cache/{identifier}")
            if staging.exists():
                shutil.rmtree(staging)
            with self.lock:
                self.active.pop(identifier, None)

    def _publish(self, identifier: str, control: dict, data: dict, payload: dict) -> None:
        from .db import Entity

        root = control["root"]
        promoted, backups = [], []
        with self.ws.lock, self.lock:
            if control["cancel"].is_set():
                raise UserError("任务已取消", "cancelled")
            datasets = payload.get("datasets", [])
            if "dataset" in payload:
                datasets = [payload["dataset"], *datasets]
            existing = self.ws.list("dataset")
            previous = []
            staged = payload.pop("staged", {})
            for dataset in datasets:
                parent = dataset.get("observation_id") or data["params"]["observation_id"]
                old = next(
                    (
                        record
                        for record in existing
                        if dataset["kind"] == "plot_crop"
                        and record["parent_id"] == parent
                        and record["data"].get("kind") == "plot_crop"
                        and record["data"]["meta"]["source_dataset_id"]
                        == dataset["meta"]["source_dataset_id"]
                    ),
                    None,
                )
                previous.append(old)
                if old and dataset.get("thumbnail_rel"):
                    # A replaced record keeps its id, so its thumbnail follows the final id.
                    thumbnail = f"thumbnails/{old['id']}.png"
                    staged = {
                        temporary: thumbnail
                        if destination == dataset["thumbnail_rel"]
                        else destination
                        for temporary, destination in staged.items()
                    }
                    dataset["thumbnail_rel"] = thumbnail
            try:
                with self.ws.session() as session:
                    for temporary, destination in staged.items():
                        target = inside(root, destination)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if target.exists():
                            backup = inside(root, f"cache/{identifier}/backup-{uid()}")
                            target.replace(backup)
                            backups.append((backup, target))
                        inside(root, temporary).replace(target)
                        promoted.append(target)
                    for temporary, destination in payload.pop("exports", {}).items():
                        target = Path(destination)
                        if target.exists():
                            raise UserError(f"输出文件已存在：{target.name}", "output_exists")
                        # Exclusive creation preserves files created after the worker preflight.
                        with target.open("xb") as destination_stream:
                            promoted.append(target)
                            with inside(root, temporary).open("rb") as source_stream:
                                while chunk := source_stream.read(8 * 1024 * 1024):
                                    if control["cancel"].is_set():
                                        raise UserError("已取消", "cancelled")
                                    destination_stream.write(chunk)
                    first_raster = True
                    for dataset, old in zip(datasets, previous, strict=True):
                        if data["type"] == "preprocess" and dataset["kind"] == "raster":
                            dataset["style"] = dataset.get("style", {}) | {"visible": first_raster}
                            first_raster = False
                        parent = dataset.get("observation_id") or data["params"]["observation_id"]
                        if old:
                            row = session.get(Entity, old["id"])
                            dataset["id"] = old["id"]
                            row.data, row.name, row.updated_at = dataset, dataset["name"], now()
                        else:
                            dataset["style"] = dataset.get("style", {}) | {"order": len(existing)}
                            session.add(
                                Entity(
                                    id=dataset["id"],
                                    kind="dataset",
                                    parent_id=parent,
                                    name=dataset["name"],
                                    data=dataset,
                                    created_at=now(),
                                    updated_at=now(),
                                )
                            )
                        self.ws.audit(
                            session, "preprocess.output", dataset["id"], {"job_id": identifier}
                        )
                    payload["dataset_ids"] = [item["id"] for item in datasets]
                    raster = next((item for item in datasets if item["kind"] == "raster"), None)
                    if raster:
                        payload["dataset_id"] = raster["id"]
                    if control["cancel"].is_set():
                        raise UserError("已取消", "cancelled")
                    control["published"] = True
            except Exception:
                for target in reversed(promoted):
                    if target.is_dir():
                        shutil.rmtree(target)
                    else:
                        target.unlink(missing_ok=True)
                for backup, target in reversed(backups):
                    backup.replace(target)
                raise

    def cancel(self, identifier: str) -> dict:
        # Signal before acquiring workspace locks so publication copies remain cancellable.
        control = self.active.get(identifier)
        if control is not None and not control.get("published"):
            control["cancel"].set()
        return self.ws.get("job", identifier)["data"]

    def shutdown(self) -> None:
        with self.lock:
            for control in self.active.values():
                control["cancel"].set()
        deadline = time.monotonic() + 8
        while self.active and time.monotonic() < deadline:
            time.sleep(0.05)
