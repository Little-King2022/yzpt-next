from __future__ import annotations

import json
import multiprocessing as mp
import os
import queue
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psutil
from loguru import logger
from sqlalchemy import select

from .agent.publication import write_journal
from .agent.repository import payload_hash
from .core import UserError, inside, now, uid
from .db import APPLICATION_EVENT_FILTER, Entity, RunEvent, ToolEffect, Workspace
from .resources import job_cache_budget

IO_KINDS = {"import", "vector_import", "vector_export", "preprocess", "phenotyping",
            "legacy_models", "raster_regression"}


def job_by_operation(
    workspace: Workspace, key: str | None, request_hash: str | None = None,
) -> dict | None:
    """Resolve a persisted intent, optionally validating the original request."""
    if key is None:
        return None
    with workspace.session() as session:
        effect = session.get(ToolEffect, key)
        if effect is None:
            return None
        job = session.get(Entity, effect.job_id)
        if job is None or job.kind != "job" or (
            request_hash is not None and job.data.get("params", {}).get("_agent_request_hash") != request_hash
        ):
            raise UserError("操作编号已用于不同任务参数", "operation_conflict", 409)
        return job.data


class WorkerProgress:
    """Bound same-phase progress traffic without dropping phase or final updates."""

    def __init__(self, messages):
        self.messages = messages
        self.last_sent = 0.0
        self.last_message: str | None = None
        self.pending: dict | None = None

    def __call__(self, value: float, message: str) -> None:
        self.pending = {"progress": value, "message": message}
        if message != self.last_message or value >= 1 or time.monotonic() - self.last_sent >= 0.1:
            self.flush()

    def flush(self) -> None:
        if self.pending is not None:
            self.messages.put(("progress", self.pending))
            self.last_message = self.pending["message"]
            self.last_sent = time.monotonic()
            self.pending = None


def configure_worker_environment(kind: str, runtime: dict | None = None) -> None:
    if os.environ.get("GDAL_CACHEMAX") == os.environ.pop("YZPT_API_GDAL_CACHE", None):
        os.environ.pop("GDAL_CACHEMAX", None)
    if kind in IO_KINDS:
        if not runtime or not isinstance(runtime.get("gdal_cache_mb"), int):
            raise UserError("任务运行配置无效", "invalid_job_runtime")
        os.environ["GDAL_CACHEMAX"] = str(runtime["gdal_cache_mb"])


def worker(kind: str, root: str, params: dict, messages, native_cancel=None) -> None:
    configure_worker_environment(kind, params.get("_runtime"))
    parent = mp.parent_process()
    if parent is not None:

        def watch_parent() -> None:
            while parent.is_alive():
                time.sleep(0.5)
            os._exit(1)

        threading.Thread(target=watch_parent, daemon=True).start()

    progress = WorkerProgress(messages)

    try:
        if kind == "import":
            from .gis import import_data

            result = import_data(Path(root), params, progress)
        elif kind == "vector_import":
            from .gis import import_vector

            result = import_vector(params, progress, root=Path(root))
        elif kind == "vector_export":
            from .gis import export_vector

            result = export_vector(Path(root), params, progress)
        elif kind == "preprocess":
            from .preprocess import run

            result = run(Path(root), params, progress)
        elif kind == "auto_label":
            from .autolabel import run

            result = run(Path(root), params, progress)
        elif kind == "phenotyping":
            from .phenotyping import run

            result = run(Path(root), params, progress)
        elif kind == "legacy_models":
            from .legacy_models import run

            result = run(Path(root), params, progress)
        elif kind == "pointcloud_traits":
            from .pointcloud import run

            result = run(Path(root), params, progress)
        elif kind == "raster_regression":
            from .raster_regression import run

            result = run(Path(root), params, progress)
        elif kind in {"analysis", "report"}:
            from .analysis import run_analysis, run_report

            execute = run_analysis if kind == "analysis" else run_report
            result = execute(Path(root), params, progress)
        elif kind == "cv":
            from .cv.jobs import run as run_cv

            result = run_cv(Path(root), params, progress, native_cancel)
        elif kind == "native_exec":
            from .agent.native import NativeExecutionRequest, NativeExecutor

            request = NativeExecutionRequest.model_validate(
                {key: value for key, value in params.items() if not key.startswith("_")}
                | {"job_id": params["_job_id"]}
            )
            execution = NativeExecutor(Path(root)).execute(request, native_cancel)
            result = {
                "execution": execution.model_dump(),
                "all_failed": execution.state != "succeeded",
            }
        else:
            raise UserError("任务类型无效", "unknown_job")
        progress.flush()
        messages.put(("result", result))
    except UserError as error:
        progress.flush()
        messages.put(("error", {"error_code": error.code, "message": error.title}))
    except BaseException as error:
        progress.flush()
        logger.exception("Job worker failed")
        messages.put(
            ("error", {"error_code": "worker_error", "message": "任务执行失败，请查看日志",
                       "error_detail": failure_detail(error)})
        )


def failure_detail(error: BaseException) -> str:
    """Technical evidence of a worker failure: the worker's own log may not reach the app log."""
    import traceback

    lines = traceback.format_exception(type(error), error, error.__traceback__)
    return "".join(lines)[-4000:]


class Events:
    def __init__(self):
        self.items: deque = deque(maxlen=2000)
        self.sequence = 0
        self.lock = threading.Lock()
        self.workspace: Workspace | None = None
        self.home: Workspace | None = None

    def attach(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def source(self) -> Workspace | None:
        """The persisted event log: the open project, else the Agentic home workspace."""
        if self.workspace and self.workspace.path:
            return self.workspace
        if self.home and self.home.path:
            return self.home
        return None

    def emit(self, event: str, data: dict, *, persist: bool = True) -> None:
        identifier = None
        if persist and self.workspace and self.workspace.path:
            with self.workspace.session() as session:
                row = RunEvent(
                    run_id=data.get("owner_run_id"),
                    data={
                        "schema_version": 1,
                        "at": now(),
                        "workspace_id": self.workspace.binding()["workspace_id"],
                        "run_id": data.get("owner_run_id"),
                        "type": event,
                        "payload": data,
                    },
                )
                session.add(row)
                session.flush()
                identifier = row.event_id
        with self.lock:
            self.sequence = identifier if identifier is not None else self.sequence + 1
            self.items.append({"id": self.sequence, "event": event, "data": data})

    def after(self, sequence: int, *, include_run_frames: bool = True) -> list:
        source = self.source()
        if source is not None:
            with source.session() as session:
                query = select(RunEvent).where(RunEvent.event_id > sequence)
                if not include_run_frames:
                    query = query.where(APPLICATION_EVENT_FILTER)
                rows = session.scalars(query.order_by(RunEvent.event_id).limit(1000))
                return [
                    {"id": row.event_id, "event": row.data["type"], "data": row.data["payload"],
                     "_envelope": row.data}
                    for row in rows
                ]
        with self.lock:
            return [item for item in self.items if item["id"] > sequence and (
                include_run_frames or item["event"] not in {
                    "agui", "ui.chunk", "text.delta", "model.frame_pending",
                }
            )]


class Jobs:
    def __init__(self, workspace: Workspace, events: Events, *, share: "Jobs | None" = None):
        self.ws, self.events = workspace, events
        self.events.attach(workspace)
        self.active: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.context = mp.get_context("spawn")
        # One process shares its CPU and GPU slots between workspaces (project and model workshop).
        self.cpu_slots = share.cpu_slots if share else 2
        self.slots = share.slots if share else threading.Semaphore(self.cpu_slots)
        self.gpu_slot = share.gpu_slot if share else threading.Semaphore(1)
        self.accepting = True
        self.on_terminal: Callable[[dict], None] | None = None

    def list(self) -> list[dict]:
        return [item["data"] for item in self.ws.list("job")]

    def require_idle(self) -> None:
        with self.lock:
            if self.active:
                raise UserError("项目仍有任务运行，请先取消或等待完成", "jobs_running", 409)

    def submit(
        self,
        kind: str,
        title: str,
        params: dict,
        *,
        operation_key: str | None = None,
        owner_run_id: str | None = None,
    ) -> dict:
        with self.ws.lock, self.lock:
            if not self.accepting:
                raise UserError("任务系统正在关闭", "jobs_stopping", 409)
            root = self.ws.require()
            binding = self.ws.binding()
            digest = payload_hash(
                {
                    "kind": kind,
                    "request": params.get("_agent_request_hash")
                    or {
                        key: value
                        for key, value in params.items()
                        if key not in {"_job_id", "_runtime"}
                    },
                }
            )
            identifier = uid()
            operation_key = operation_key or "classic:" + identifier
            params = params | {"_job_id": identifier}
            max_runtime = (
                float(params.get("timeout_seconds", 3600)) if kind == "native_exec" else 86400
            )
            if max_runtime <= 0 or max_runtime > 86400:
                raise UserError("任务执行期限无效", "invalid_job_runtime")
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
                "operation_key": operation_key,
                "owner_run_id": owner_run_id,
                "workspace_id": binding["workspace_id"],
                "workspace_epoch": self.ws.epoch,
                "execution_policy": {"max_runtime_seconds": max_runtime},
                "publication_state": "accepted",
            }
            with self.ws.session() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                effect = session.get(ToolEffect, operation_key)
                if effect:
                    if effect.payload_hash != digest:
                        raise UserError("操作编号已用于不同任务参数", "operation_conflict", 409)
                    return session.get(Entity, effect.job_id).data
                session.add(
                    Entity(
                        id=identifier,
                        kind="job",
                        name=title,
                        data=data,
                        created_at=now(),
                        updated_at=now(),
                    )
                )
                session.add(
                    ToolEffect(
                        operation_key=operation_key,
                        payload_hash=digest,
                        job_id=identifier,
                        data={
                            "state": "accepted",
                            "job_id": identifier,
                            "owner_run_id": owner_run_id,
                        },
                    )
                )
                self._persistent_event(session, "job.created", data)
            control = {
                "cancel": threading.Event(),
                "process": None,
                "root": root,
                "binding": binding,
                "cleanup_lock": threading.RLock(),
            }
            self.active[identifier] = control
            self.events.emit("job.created", data, persist=False)
            thread = threading.Thread(target=self._run, args=(identifier, control), daemon=True)
            control["thread"] = thread
            thread.start()
            return data

    def update(self, identifier: str, change: dict) -> dict:
        with self.ws.lock:
            control = self.active.get(identifier)
            if control:
                self.ws.assert_binding(control["binding"])
            with self.ws.session() as session:
                row = session.get(Entity, identifier)
                if row is None or row.kind != "job":
                    raise UserError("任务不存在", "not_found", 404)
                data = row.data | change
                row.data, row.updated_at = data, now()
                terminal = data["state"] in {"succeeded", "failed", "cancelled"}
                event_type = "job.finished" if terminal else "job.updated"
                self._persistent_event(session, event_type, data)
                if terminal and data.get("operation_key"):
                    effect = session.get(ToolEffect, data["operation_key"])
                    if effect:
                        effect.data = effect.data | {
                            "state": data["state"],
                            "result": data.get("result"),
                        }
            self.events.emit(event_type, data, persist=False)
        if terminal and self.on_terminal:
            self.on_terminal(data)
        return data

    @staticmethod
    def _persistent_event(session, event_type: str, data: dict) -> None:
        session.add(
            RunEvent(
                run_id=data.get("owner_run_id"),
                data={
                    "schema_version": 1,
                    "at": now(),
                    "workspace_id": data.get("workspace_id"),
                    "run_id": data.get("owner_run_id"),
                    "job_id": data["id"],
                    "type": event_type,
                    "payload": data,
                },
            )
        )

    def _run(self, identifier: str, control: dict) -> None:
        messages = self.context.Queue()
        try:
            with self.ws.lock:
                self.ws.assert_binding(control["binding"])
                data = self.ws.get("job", identifier)["data"]
        except UserError:
            messages.close()
            with self.lock:
                self.active.pop(identifier, None)
            return
        gpu = data["params"].get("device") == "cuda:0"
        slot = self.gpu_slot if gpu else self.slots
        acquired = False
        pending_terminal = None
        try:
            while not control["cancel"].is_set():
                if slot.acquire(timeout=0.1):
                    acquired = True
                    control["slot"] = slot
                    break
            if not acquired:
                return
            if control["cancel"].is_set():
                return
            seconds = data.get("execution_policy", {}).get("max_runtime_seconds", 86400)
            change = {
                "state": "running",
                "message": "运行中",
                "started_at": now(),
                "deadline_at": (
                    datetime.now(timezone.utc) + timedelta(seconds=seconds)
                ).isoformat(),
            }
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
            native_cancel = (
                self.context.Event() if data["type"] in {"native_exec", "cv"} else None
            )
            control["native_cancel"] = native_cancel
            process = self.context.Process(
                target=worker,
                args=(data["type"], str(control["root"]), data["params"], messages, native_cancel),
                daemon=True,
            )
            control["process"] = process
            process.start()
            self.update(
                identifier,
                {
                    "process_identity": {
                        "pid": process.pid,
                        "created_at": psutil.Process(process.pid).create_time(),
                    }
                },
            )
            deadline = time.monotonic() + seconds
            terminal = False
            while not control["cancel"].is_set():
                if time.monotonic() >= deadline:
                    pending_terminal = {
                        "state": "failed",
                        "error_code": "deadline_exceeded",
                        "message": "任务已超过执行期限",
                        "finished_at": now(),
                    }
                    terminal = True
                    break
                try:
                    kind, payload = messages.get(timeout=0.15)
                except queue.Empty:
                    if not process.is_alive():
                        # Allow the multiprocessing feeder a bounded drain interval.
                        try:
                            kind, payload = messages.get(timeout=0.3)
                        except queue.Empty:
                            pending_terminal = {
                                "state": "failed",
                                "error_code": "worker_crashed",
                                "message": "任务进程异常退出",
                                "error_detail": f"Worker process exited with code {process.exitcode}"
                                " before reporting a result (native crash or out of memory).",
                                "finished_at": now(),
                            }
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
                    terminal = True
                    break
                elif kind == "error":
                    state = (
                        "cancelled"
                        if control["cancel"].is_set() or payload.get("error_code") == "cancelled"
                        else "failed"
                    )
                    pending_terminal = payload | {"state": state, "finished_at": now()}
                    terminal = True
                    break
            if not terminal:
                pending_terminal = {"state": "cancelled", "message": "已取消", "finished_at": now()}
        except UserError as error:
            pending_terminal = {
                "state": "cancelled" if error.code == "cancelled" else "failed",
                "error_code": error.code,
                "message": error.title,
                "finished_at": now(),
            }
        except Exception:
            logger.exception("Job supervision failed")
            pending_terminal = {
                "state": "failed",
                "error_code": "supervisor_error",
                "message": "任务执行失败，请查看日志",
                "finished_at": now(),
            }
        finally:
            control["pending_terminal"] = pending_terminal
            self._finish_control(identifier, control, data)
            messages.close()

    def _finish_control(self, identifier: str, control: dict, data: dict) -> None:
        """Retain ownership and the slot until the entire execution has been reaped."""
        with control["cleanup_lock"]:
            if control.get("settled"):
                return
            try:
                process = control.get("process")
                if process is not None and process.pid:
                    native_cancel = control.get("native_cancel")
                    if (
                        native_cancel is not None
                        and control.get("pending_terminal")
                        and process.is_alive()
                    ):
                        # Let the worker reap its owned subprocesses before terminating the worker.
                        native_cancel.set()
                        if data["type"] == "cv":
                            from .cv.runtime import CV_WORKER_CANCEL_GRACE

                            process.join(timeout=CV_WORKER_CANCEL_GRACE)
                        else:
                            process.join(timeout=2)
                    else:
                        process.join(timeout=0.3)
                    if process.is_alive():
                        process.terminate()
                        process.join(timeout=3)
                    if process.is_alive():
                        process.kill()
                        process.join(timeout=5)
                    if process.is_alive():
                        raise UserError("任务进程尚未退出", "process_cleanup_pending", 409)
                if data["type"] == "native_exec":
                    self._reconcile_native(identifier, data, control["root"])
                if process is not None:
                    process.close()
                    control.pop("process", None)
                control["cleanup_confirmed"] = True
            except Exception:
                logger.exception("Job {} process cleanup remains pending", identifier)
                with self.ws.lock:
                    self.ws.assert_binding(control["binding"])
                    self.update(
                        identifier, {"supervisor_state": "cleanup_pending", "message": "进程回收中"}
                    )
                return
            try:
                with self.ws.lock:
                    self.ws.assert_binding(control["binding"])
                    current = self.ws.get("job", identifier)["data"]
                    if current["state"] in ("running", "queued"):
                        self.update(
                            identifier,
                            (
                                control.get("pending_terminal")
                                or {
                                    "state": "cancelled",
                                    "message": "已取消",
                                }
                            )
                            | {"finished_at": now(), "supervisor_state": "stopped"},
                        )
            except UserError as error:
                if error.code != "workspace_changed":
                    logger.exception("Unable to settle job {} after process cleanup", identifier)
                else:
                    logger.warning("Discarded callback from old workspace for job {}", identifier)
            finally:
                if control.get("slot"):
                    control.pop("slot").release()
                staging = inside(control["root"], f"cache/{identifier}")
                journal_path = (
                    control["root"] / "results/job-publication" / identifier / "publication.json"
                )
                journal = (
                    json.loads(journal_path.read_text("utf-8")) if journal_path.exists() else None
                )
                if staging.exists() and (
                    not journal or journal["phase"] in {"published", "rolled_back"}
                ):
                    shutil.rmtree(staging)
                with self.lock:
                    self.active.pop(identifier, None)
                control["settled"] = True

    def _reconcile_native(self, identifier: str, data: dict, root: Path) -> None:
        directory = inside(root, "results/agent/" + data["params"]["run_id"])
        for path in directory.glob("*/execution.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("job_id") == identifier and record.get("state") == "running":
                if record.get("pid") and psutil.pid_exists(record["pid"]):
                    process = psutil.Process(record["pid"])
                    if process.create_time() == record.get("process_created_at"):
                        process.wait(timeout=5)
                record.update(state="interrupted", finished_at=now(), error="所属任务进程已退出")
                write_journal(path, record)

    def _register_artifact(
        self,
        session,
        identifier: str,
        data: dict,
        path: Path,
        control: dict,
        dataset: dict | None = None,
    ) -> str:
        import hashlib

        root = control["root"]
        if not path.exists():
            raise UserError("任务产物文件缺失", "artifact_missing")
        digest = hashlib.sha256()
        size = 0
        files = sorted(path.rglob("*")) if path.is_dir() else [path]
        for candidate in files:
            if not candidate.is_file():
                continue
            if path.is_dir():
                digest.update(candidate.relative_to(path).as_posix().encode("utf-8"))
            with candidate.open("rb") as stream:
                while chunk := stream.read(8 * 1024 * 1024):
                    if control["cancel"].is_set():
                        raise UserError("已取消", "cancelled")
                    digest.update(chunk)
                    size += len(chunk)
        artifact_id = uid()
        details = {
            "id": artifact_id,
            "job_id": identifier,
            "run_id": data.get("owner_run_id"),
            "dataset_id": dataset["id"] if dataset else None,
            "path_rel": path.relative_to(root).as_posix() if path.is_relative_to(root) else None,
            "external_path": str(path) if not path.is_relative_to(root) else None,
            "sha256": digest.hexdigest(),
            "size_bytes": size,
            "validation_state": "validated",
            "storage": "replaceable_cache"
            if dataset and dataset.get("kind") == "plot_crop"
            else "versioned",
            "created_at": now(),
            "inputs": data.get("params", {}),
        }
        session.add(
            Entity(
                id=artifact_id,
                kind="artifact",
                parent_id=identifier,
                name=path.name,
                data=details,
                created_at=now(),
                updated_at=now(),
            )
        )
        session.add(
            RunEvent(
                run_id=data.get("owner_run_id"),
                data={
                    "schema_version": 1,
                    "at": now(),
                    "workspace_id": data.get("workspace_id"),
                    "run_id": data.get("owner_run_id"),
                    "job_id": identifier,
                    "type": "artifact.created",
                    "payload": details,
                },
            )
        )
        return artifact_id

    def _publish(self, identifier: str, control: dict, data: dict, payload: dict) -> None:
        from .db import Entity

        root = control["root"]
        promoted, backups = [], []
        with self.ws.lock, self.lock:
            self.ws.assert_binding(control["binding"])
            if control["cancel"].is_set():
                raise UserError("任务已取消", "cancelled")
            datasets = payload.get("datasets", [])
            if "dataset" in payload:
                datasets = [payload["dataset"], *datasets]
            existing = self.ws.list("dataset")
            previous = []
            staged = payload.pop("staged", {})
            journal_path = root / "results" / "job-publication" / identifier / "publication.json"
            journal = {
                "job_id": identifier,
                "phase": "produced",
                "actions": [],
                "created_at": now(),
                "manifest": payload,
            }
            write_journal(journal_path, journal)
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
                        backup = (
                            inside(root, f"cache/{identifier}/backup-{uid()}")
                            if target.exists()
                            else None
                        )
                        journal["actions"].append(
                            {
                                "temporary": temporary,
                                "destination": destination,
                                "backup": backup.relative_to(root).as_posix() if backup else None,
                            }
                        )
                        write_journal(journal_path, journal)
                        if target.exists():
                            target.replace(backup)
                            backups.append((backup, target))
                        inside(root, temporary).replace(target)
                        promoted.append(target)
                    for temporary, destination in payload.pop("exports", {}).items():
                        target = Path(destination)
                        if target.exists():
                            raise UserError(f"输出文件已存在：{target.name}", "output_exists")
                        # Exclusive creation preserves files created after the worker preflight.
                        journal["actions"].append(
                            {"temporary": temporary, "destination": destination, "external": True}
                        )
                        write_journal(journal_path, journal)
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
                            from .services.presentation import initial_layer_order

                            dataset["style"] = dataset.get("style", {}) | {
                                "order": initial_layer_order(existing, dataset, parent)}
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
                    artifact_ids = []
                    for dataset in datasets:
                        if dataset.get("path_rel"):
                            artifact_ids.append(
                                self._register_artifact(
                                    session,
                                    identifier,
                                    data,
                                    inside(root, dataset["path_rel"]),
                                    control,
                                    dataset,
                                )
                            )
                    if payload.get("execution"):
                        execution = payload["execution"]
                        for reference in [
                            execution.get("manifest_ref"),
                            execution.get("script_ref"),
                            (execution.get("stdout") or {}).get("path"),
                            (execution.get("stderr") or {}).get("path"),
                        ]:
                            if reference:
                                artifact_ids.append(
                                    self._register_artifact(
                                        session,
                                        identifier,
                                        data,
                                        inside(root, reference),
                                        control,
                                    )
                                )
                    for reference in dict.fromkeys(payload.get("files", [])):
                        artifact_ids.append(
                            self._register_artifact(
                                session, identifier, data, inside(root, reference), control,
                            )
                        )
                    if data["type"] == "phenotyping":
                        from .services.phenotyping import publish_measurements

                        publish_measurements(self.ws, session, identifier, data, payload)
                    elif data["type"] == "legacy_models":
                        from .services.legacy_models import publish

                        publish(self.ws, session, identifier, data, payload)
                    elif data["type"] == "pointcloud_traits":
                        from .services.pointcloud import publish_pointcloud

                        publish_pointcloud(self.ws, session, identifier, data, payload)
                    elif data["type"] == "raster_regression":
                        from .services.raster_regression import publish_regression

                        publish_regression(self.ws, session, identifier, data, payload)
                    elif data["type"] == "cv":
                        from .cv.service import publish_cv

                        publish_cv(self.ws, session, identifier, data, payload)
                    elif data["type"] in {"analysis", "report"}:
                        from .services.analysis import publish_analysis, publish_report

                        publish = publish_analysis if data["type"] == "analysis" else publish_report
                        publish(self.ws, session, identifier, data, payload)
                    payload["artifact_ids"] = list(dict.fromkeys(artifact_ids))
                    raster = next((item for item in datasets if item["kind"] == "raster"), None)
                    if raster:
                        payload["dataset_id"] = raster["id"]
                    if control["cancel"].is_set():
                        raise UserError("已取消", "cancelled")
                    job_row = session.get(Entity, identifier)
                    job_row.data = job_row.data | {
                        "publication_state": "published",
                        "result": payload,
                        "state": "failed" if payload.get("all_failed") else "succeeded",
                        "message": "全部处理失败" if payload.get("all_failed") else "已完成",
                        "finished_at": now(),
                        "progress": 1,
                    }
                    published_job = job_row.data
                    self._persistent_event(session, "job.finished", published_job)
                    effect = (
                        session.get(ToolEffect, job_row.data.get("operation_key"))
                        if job_row.data.get("operation_key")
                        else None
                    )
                    if effect:
                        effect.data = effect.data | {
                            "state": job_row.data["state"],
                            "result": payload,
                        }
                control["published"] = True
                if self.on_terminal:
                    self.on_terminal(published_job)
                journal["phase"] = "published"
                write_journal(journal_path, journal)
            except Exception:
                if self.ws.get("job", identifier)["data"].get("publication_state") == "published":
                    # The DB is authoritative if writing the post-commit journal failed.
                    control["published"] = True
                    logger.exception("Publication committed; journal will reconcile on reopen")
                    return
                for target in reversed(promoted):
                    if target.is_dir():
                        shutil.rmtree(target)
                    else:
                        target.unlink(missing_ok=True)
                for backup, target in reversed(backups):
                    backup.replace(target)
                journal["phase"] = "rolled_back"
                write_journal(journal_path, journal)
                raise

    def cancel(self, identifier: str) -> dict:
        # Signal before acquiring workspace locks so publication copies remain cancellable.
        control = self.active.get(identifier)
        if control is not None and not control.get("published"):
            control["cancel"].set()
            if (native_cancel := control.get("native_cancel")) is not None:
                native_cancel.set()
        with self.ws.lock:
            data = self.ws.get("job", identifier)["data"]
            if (
                control is not None
                and not control.get("published")
                and data["state"] in {"queued", "running"}
            ):
                return self.update(identifier, {"cancel_requested_at": now(), "message": "取消中"})
            return data

    def shutdown(self) -> None:
        with self.lock:
            self.accepting = False
            controls = list(self.active.values())
            for control in controls:
                control["cancel"].set()
        deadline = time.monotonic() + 8
        for control in controls:
            thread = control.get("thread")
            if thread:
                thread.join(timeout=max(0, deadline - time.monotonic()))
        with self.lock:
            pending = list(self.active.items())
        for identifier, control in pending:
            data = self.ws.get("job", identifier)["data"]
            self._finish_control(identifier, control, data)
            thread = control.get("thread")
            if thread and thread.is_alive():
                thread.join(timeout=5)
        if self.active or any(
            control.get("thread") and control["thread"].is_alive() for control in controls
        ):
            raise UserError("仍在回收任务进程，项目尚未关闭", "jobs_shutdown_pending", 409)
