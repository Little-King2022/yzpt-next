"""Measure the actual /events generator against an isolated real SQLite snapshot.

Run this same script in separate processes with --source-root pointing at the
before/after checkout. No app lifespan, models, jobs or external services start.
The workspace must be a disposable copy: --migrate upgrades that copy only.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import statistics
import sys
import time
from pathlib import Path


async def measure(args):
    sys.path.insert(0, str(args.source_root.resolve() / "backend"))
    from app.api import create_app
    from app.core import Settings
    from sqlalchemy import event

    api = create_app(settings=Settings(args.output.parent / "isolated-settings"))
    workspace = api.state.workspace
    workspace.connect(args.workspace.resolve())
    if args.migrate:
        workspace.migrate()
    with workspace.engine.connect() as connection:
        target = connection.exec_driver_sql(
            "SELECT max(event_id) FROM run_event WHERE json_extract(data, '$.type') "
            "NOT IN ('ui.chunk','agui','text.delta','model.frame_pending')"
        ).scalar() or 0
        source_counts = dict(connection.exec_driver_sql(
            "SELECT json_extract(data, '$.type'), count(*) FROM run_event "
            "GROUP BY json_extract(data, '$.type')"
        ).all())
    endpoint = next(route.endpoint for route in api.routes
                    if getattr(route, "path", None) == "/api/v1/events")
    statements = 0

    @event.listens_for(workspace.engine, "before_cursor_execute")
    def count_sql(*_):
        nonlocal statements
        statements += 1

    class Request:
        def __init__(self):
            self.headers = {}

        async def is_disconnected(self):
            return False

    samples = []
    try:
        for repetition in range(args.repeats):
            statements = 0
            digest = hashlib.sha256()
            frames = total_bytes = heartbeats = 0
            started = time.perf_counter()
            response = await endpoint(Request(), last_event_id="0", workspace_epoch=None)
            try:
                async for chunk in response.body_iterator:
                    if target == 0:
                        break
                    if chunk.startswith(":"):
                        heartbeats += 1
                        continue
                    parts = chunk.splitlines()
                    identifier = int(parts[0].removeprefix("id: "))
                    payload = json.loads(parts[2].removeprefix("data: "))
                    # Canonical comparison covers content, association, order and cursors.
                    canonical = json.dumps([identifier, parts[1], payload],
                                           sort_keys=True, ensure_ascii=False).encode()
                    digest.update(canonical)
                    frames += 1
                    total_bytes += len(chunk.encode())
                    if identifier >= target:
                        break
            finally:
                await response.body_iterator.aclose()
            samples.append({
                "seconds": time.perf_counter() - started, "sql_statements": statements,
                "frames": frames, "wire_bytes": total_bytes, "heartbeats": heartbeats,
                "sha256": digest.hexdigest(),
            })
            print(json.dumps({"sample": repetition + 1, **samples[-1]}), flush=True)
    finally:
        workspace.close()
        api.state.telemetry.close()
    result = {
        "source_root": str(args.source_root.resolve()), "workspace": str(args.workspace.resolve()),
        "python": sys.version, "platform": platform.platform(),
        "method": "real /events async generator through last visible persisted event; no network",
        "source_event_counts": source_counts, "target_cursor": target, "samples": samples,
        "median_seconds": statistics.median(item["seconds"] for item in samples),
    }
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--migrate", action="store_true")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(measure(args))


if __name__ == "__main__":
    main()
