"""Compare storage paths against an immutable real-workspace SQLite snapshot.

Run each source revision in a separate process. Only the disposable --workdir is
written; the supplied snapshot is opened read-only and copied with SQLite backup.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import statistics
import sys
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--implementation-root", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    sys.path.insert(0, str(args.implementation_root.resolve() / "backend"))
    from app import db
    from app.core import Settings
    from app.db import Entity, RunEvent, Workspace
    from app.jobs import Events
    from app.services.phenotyping import publish_measurements
    from sqlalchemy import delete, select

    args.workdir.mkdir(parents=True, exist_ok=False)
    target = args.workdir / "workspace"
    target.mkdir()
    with (sqlite3.connect(args.snapshot.resolve().as_uri() + "?mode=ro", uri=True) as source,
          sqlite3.connect(target / "yzpt.db") as destination):
        source.backup(destination)
    workspace = Workspace(Settings(args.workdir / "settings"))
    workspace.connect(target)
    original_upgrade = db.command.upgrade
    upgrade_timings = []

    def timed_upgrade(*positional, **keywords):
        started = time.perf_counter()
        try:
            return original_upgrade(*positional, **keywords)
        finally:
            upgrade_timings.append((time.perf_counter() - started) * 1000)

    db.command.upgrade = timed_upgrade
    started = time.perf_counter()
    try:
        workspace.migrate(existing=True)
    finally:
        db.command.upgrade = original_upgrade
    migration_ms = (time.perf_counter() - started) * 1000
    output = {"platform": platform.platform(), "python": platform.python_version(),
              "implementation_root": str(args.implementation_root), "snapshot": str(args.snapshot),
              "repeats": args.repeats, "migration_ms": migration_ms,
              "alembic_upgrade_ms": sum(upgrade_timings),
              "snapshot_bytes": args.snapshot.stat().st_size,
              "cache_condition": "Repeated same-process calls; OS cache not flushed", "metrics": {}}

    def measure(name, function, repeats=None):
        samples = []
        result = None
        for _ in range(repeats or args.repeats):
            start = time.perf_counter()
            result = function()
            samples.append((time.perf_counter() - start) * 1000)
        ordered = sorted(samples)
        output["metrics"][name] = {"samples_ms": samples, "median_ms": statistics.median(samples),
                                    "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * .95))]}
        return result

    project_id = workspace.list("project")[0]["id"]

    def project_reads():
        for _ in range(100):
            workspace.get("project", project_id)

    measure("100_project_gets", project_reads)
    event_type = db.json_text(RunEvent.data, "type") if hasattr(db, "json_text") else (
        RunEvent.data["type"].as_string())

    def pending_cleanup():
        with workspace.session() as session:
            result = session.execute(delete(RunEvent).where(event_type == db.MODEL_FRAME_PENDING))
            assert result.rowcount == 0, "Use a settled snapshot without pending model frames"

    measure("restart_pending_event_cleanup", pending_cleanup)
    events = Events()
    events.attach(workspace)

    def application_replay():
        cursor = 0
        application = []
        while True:
            batch = events.after(cursor, include_run_frames=False) if hasattr(db, "json_text") else (
                events.after(cursor))
            if not batch:
                break
            cursor = batch[-1]["id"]
            application.extend({key: item[key] for key in ("id", "event", "data")} for item in batch
                               if item["event"] not in {"agui", "ui.chunk", "text.delta", "model.frame_pending"})
        return application

    replay = measure("application_events_replay", application_replay, min(args.repeats, 3))
    output["application_event_count"] = len(replay)
    output["application_event_sha256"] = hashlib.sha256(json.dumps(
        replay, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    with workspace.session() as session:
        rows = list(session.scalars(select(Entity).where(Entity.kind == "trait_measurement")))
        groups = {}
        for row in rows:
            groups.setdefault(row.data["job_id"], []).append(row.data)
        job_id, measurements = max(groups.items(), key=lambda item: len(item[1]))
        algorithm = next(row.data for row in session.scalars(select(Entity).where(
            Entity.kind == "algorithm_run",
        )) if row.data["job_id"] == job_id)
    output["publication_measurements"] = len(measurements)
    publication = Workspace(Settings(args.workdir / "publication-settings"))
    publication.create(args.workdir / "publication", {"name": "Real measurement replay", "region_code": "320682"})
    publication_samples = []
    for _ in range(args.repeats):
        with publication.session() as session:
            session.execute(delete(Entity).where(Entity.kind.in_(("algorithm_run", "trait_measurement", "audit"))))
        payload = {"algorithm_run": algorithm.copy(), "measurements": measurements}
        started = time.perf_counter()
        with publication.session() as session:
            publish_measurements(publication, session, job_id, {}, payload)
        publication_samples.append((time.perf_counter() - started) * 1000)
    output["metrics"]["real_measurement_publication"] = {
        "samples_ms": publication_samples, "median_ms": statistics.median(publication_samples),
        "p95_ms": max(publication_samples),
    }
    with publication.session() as session:
        published = sorted((row.id, row.data) for row in session.scalars(select(Entity).where(
            Entity.kind.in_(("algorithm_run", "trait_measurement")),
        )))
    output["publication_sha256"] = hashlib.sha256(json.dumps(
        published, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    publication.close()
    workspace.close()
    output["migrated_database_bytes"] = (target / "yzpt.db").stat().st_size
    output["migration_backup_bytes"] = sum(path.stat().st_size for path in target.glob("yzpt.backup-*.db"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
