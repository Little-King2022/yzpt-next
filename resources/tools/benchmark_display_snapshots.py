"""Compare public SSE replay and display checkpoints using an isolated real database copy.

The source workspace must be a disposable copy: this tool migrates it and writes derived
display caches. It never calls a model or changes recorded conversation content.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top", type=int, default=3)
    parser.add_argument("--conversation")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "backend"))
    from sqlalchemy import func, select

    from app.agent.agui import sse
    from app.agent.display import _cache_path, display_snapshot
    from app.agent.live_frames import LiveModelFrames
    from app.agent.repository import AgentRepository, visible_runs
    from app.core import Settings
    from app.db import AgentRun, RunEvent, Workspace, json_text

    args.output.mkdir(parents=True, exist_ok=False)
    ws = Workspace(Settings(args.output / "settings"))
    ws.connect(args.workspace.resolve())
    ws.migrate()
    repository = AgentRepository(ws)
    frames = LiveModelFrames(repository)
    with ws.session() as session:
        identifiers = list(session.scalars(select(AgentRun.id).join(
            RunEvent, RunEvent.run_id == AgentRun.id,
        ).where(
            json_text(RunEvent.data, "type") == "agui",
            json_text(AgentRun.data, "conversation_id") != "bot-heartbeat-internal",
            json_text(AgentRun.data, "status").in_((
                "completed", "failed", "cancelled", "interrupted", "paused",
                "waiting_input", "waiting_approval", "budget_exhausted",
            )),
        ).group_by(AgentRun.id).order_by(func.count().desc()).limit(args.top)))
    if args.conversation:
        with ws.session() as session:
            identifiers = list(dict.fromkeys(identifiers + [
                run["id"] for run in visible_runs(repository.root_runs(args.conversation, session))
            ]))

    async def replay(run_id: str) -> str:
        return "".join([part async for part in sse(
            repository, run_id, live_events=frames.events, batch_bytes=65536,
        )])

    def timed(operation):
        start = time.perf_counter()
        result = operation()
        return result, (time.perf_counter() - start) * 1000

    report = {"boundary": "public event replay or checkpoint lookup/build plus JSON serialization; no HTTP, renderer or model",
              "workspace": str(args.workspace.resolve()), "repeats": args.repeats, "cases": []}
    try:
        for identifier in identifiers:
            cache_present = _cache_path(ws.require(), identifier).exists()
            original, replay_first_ms = timed(lambda: asyncio.run(replay(identifier)))
            snapshot, build_ms = timed(lambda: display_snapshot(repository, identifier).model_dump_json())
            samples = {"sse": [], "snapshot": []}
            for sample in range(args.repeats):
                for kind in (("sse", "snapshot") if sample % 2 == 0 else ("snapshot", "sse")):
                    value, elapsed = timed(
                        (lambda: asyncio.run(replay(identifier))) if kind == "sse"
                        else (lambda: display_snapshot(repository, identifier).model_dump_json()),
                    )
                    assert value == (original if kind == "sse" else snapshot), "Source changed during benchmark"
                    samples[kind].append(elapsed)
            fixture = {"run_id": identifier, "sse": original, "snapshot": json.loads(snapshot)}
            fixture_name = hashlib.sha256(identifier.encode()).hexdigest()[:24] + ".json"
            (args.output / fixture_name).write_text(json.dumps(fixture, ensure_ascii=False), "utf-8")
            item = {"run_id": identifier, "fixture": fixture_name, "cache_existed_before": cache_present,
                    "first_sse_ms": replay_first_ms, "first_snapshot_ms": build_ms,
                    "sse_bytes": len(original.encode("utf-8")), "snapshot_bytes": len(snapshot.encode("utf-8")),
                    "snapshot_events": len(fixture["snapshot"]["events"]),
                    "complete": fixture["snapshot"]["complete"],
                    "samples_ms": samples,
                    "medians_ms": {key: statistics.median(values) for key, values in samples.items()}}
            report["cases"].append(item)
            print(json.dumps({key: item[key] for key in ("run_id", "first_snapshot_ms", "medians_ms")}), flush=True)
        (args.output / "results.json").write_text(json.dumps(report, indent=2), "utf-8")
    finally:
        ws.close()


if __name__ == "__main__":
    main()
