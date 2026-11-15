# SPDX-License-Identifier: AGPL-3.0-only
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


def worker(kind: str, root: str, params: dict, messages) -> None:
    if os.environ.get("GDAL_CACHEMAX") == os.environ.pop("YZPT_API_GDAL_CACHE", None):
        os.environ.pop("GDAL_CACHEMAX", None)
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
        self.slots = threading.Semaphore(2)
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
            self.update(identifier, {"state": "running", "message": "运行中"})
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
                    for temporary, destination in payload.pop("staged", {}).items():
                        inside(control["root"], temporary).replace(
                            inside(control["root"], destination)
                        )
                    if "dataset" in payload:
                        dataset = payload["dataset"]
                        dataset["style"] = dataset.get("style", {}) | {
                            "order": len(self.ws.list("dataset"))
                        }
                        payload["dataset_id"] = dataset["id"]
                        self.ws.add(
                            "dataset", dataset, data["params"]["observation_id"], dataset["id"]
                        )
                    self.update(
                        identifier,
                        {
                            "state": "succeeded",
                            "progress": 1,
                            "message": "已完成",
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
                    "state": "failed",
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

    def cancel(self, identifier: str) -> dict:
        self.ws.get("job", identifier)
        with self.lock:
            if identifier in self.active:
                self.active[identifier]["cancel"].set()
        return self.ws.get("job", identifier)["data"]

    def shutdown(self) -> None:
        with self.lock:
            for control in self.active.values():
                control["cancel"].set()
        deadline = time.monotonic() + 8
        while self.active and time.monotonic() < deadline:
            time.sleep(0.05)
