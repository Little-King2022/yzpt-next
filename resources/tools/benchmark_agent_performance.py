"""Measure real Agent records from an isolated workspace database copy.

The JSON report contains timings and output hashes, never transcript contents.
Use --code-root with an archived baseline tree for a reproducible before/after comparison.
"""

from __future__ import annotations

import argparse
import asyncio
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
    parser.add_argument("--code-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--top", type=int, default=3)
    parser.add_argument("--migrate", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.code_root / "backend"))
    from app.agent.agui import sse
    from app.agent.repository import AgentRepository
    from app.agent.tasks import run_tasks
    from app.core import Settings
    from app.db import Workspace

    ws = Workspace(Settings(args.output.parent / "benchmark-settings"))
    ws.connect(args.workspace)
    if args.migrate:
        ws.migrate()
    repository = AgentRepository(ws)
    with sqlite3.connect(args.workspace / "yzpt.db") as db:
        selected = db.execute("""
            SELECT r.id, COUNT(e.event_id), json_extract(r.data, '$.public_identifiers_filtered')
            FROM agent_run r JOIN run_event e ON e.run_id = r.id
            WHERE json_extract(r.data, '$.status') IN ('completed', 'failed', 'cancelled',
                'interrupted', 'paused', 'waiting_input', 'waiting_approval', 'waiting_job')
            GROUP BY r.id ORDER BY COUNT(e.event_id) DESC LIMIT ?
        """, (args.top,)).fetchall()
        cases = []
        for identifier, count, filtered in selected:
            ids = db.execute("SELECT event_id FROM run_event WHERE run_id = ? ORDER BY event_id",
                             (identifier,)).fetchall()
            cases.append((identifier, count, filtered, ids[max(0, int(len(ids) * .95) - 1)][0]))

    def measure(operation):
        samples = []
        digests = set()
        sizes = set()
        for _ in range(args.repeats):
            start = time.perf_counter()
            result = operation()
            samples.append((time.perf_counter() - start) * 1000)
            encoded = result if isinstance(result, bytes) else json.dumps(
                result, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")
            digests.add(hashlib.sha256(encoded).hexdigest())
            sizes.add(len(encoded))
        assert len(digests) == len(sizes) == 1, "The benchmark source changed during measurement"
        return {"milliseconds": samples, "median_ms": statistics.median(samples),
                "sha256": digests.pop(), "result_bytes": sizes.pop()}

    async def replay(identifier, after):
        return "".join([chunk async for chunk in sse(repository, identifier, after)]).encode("utf-8")

    results = []
    for identifier, count, filtered, cursor in cases:
        item = {"run_id": identifier, "events": count, "producer_filtered": bool(filtered),
                "tail_after": cursor}
        item["tasks"] = measure(lambda identifier=identifier: [
            task.model_dump(mode="json") for task in run_tasks(repository, identifier)
        ])
        item["agui_full"] = measure(lambda identifier=identifier: asyncio.run(replay(identifier, 0)))
        item["agui_tail"] = measure(lambda identifier=identifier, cursor=cursor: asyncio.run(replay(identifier, cursor)))
        results.append(item)
        print(json.dumps({"run_id": identifier, "events": count,
                          "median_ms": {key: item[key]["median_ms"] for key in ("tasks", "agui_full", "agui_tail")}}))
    ws.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"label": args.label, "platform": platform.platform(),
                                      "python": platform.python_version(), "repeats": args.repeats,
                                      "workspace": str(args.workspace), "results": results}, indent=2), "utf-8")


if __name__ == "__main__":
    main()
