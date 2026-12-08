"""Replay actual public checkpoint files through the complete application save path.

All writes target a new destination. Provider-encrypted continuation data is not read;
this measures public-history projection, SDK checkpoint persistence/pruning and SQLite mirroring.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import shutil
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--source-run-directory", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=False)
    db_dir = args.destination / "workspace"
    db_dir.mkdir()
    shutil.copy2(args.database, db_dir / "yzpt.db")
    sys.path.insert(0, str(args.code_root / "backend"))
    from app.agent.persistence import ApplicationStepStore
    from app.agent.repository import AgentRepository
    from app.core import Settings
    from app.db import AgentRun, Workspace
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_ai_harness.step_persistence import ContinuableSnapshot
    from pydantic_ai_harness.step_persistence._store import STORED_HISTORY_CONTEXT

    ws = Workspace(Settings(args.destination / "settings"))
    ws.connect(db_dir)
    repo = AgentRepository(ws)
    run_id = args.source_run_directory.name
    with ws.session() as session:
        row = session.get(AgentRun, run_id)
        if row is None:
            raise ValueError("The source run is not present in the copied database")
        row.data = row.data | {"workspace_epoch": ws.epoch}
    store = ApplicationStepStore(args.destination / "steps", repo, lambda: None)
    paths = sorted((args.source_run_directory / "snapshots").glob("*.json"), key=lambda path: int(path.stem))
    samples = []

    async def replay():
        for index, path in enumerate(paths):
            data = json.loads(path.read_text("utf-8"))
            snapshot = ContinuableSnapshot(
                run_id=data["run_id"], step_index=data["step_index"],
                messages=ModelMessagesTypeAdapter.validate_python(data["messages"], context=STORED_HISTORY_CONTEXT),
                conversation_id=data.get("conversation_id"), parent_run_id=data.get("parent_run_id"),
                agent_name=data.get("agent_name"), timestamp=datetime.fromisoformat(data["timestamp"]),
                state=data.get("state", "complete"), idempotency_key=data.get("idempotency_key"),
            )
            start = time.perf_counter()
            await store.save_snapshot(snapshot)
            samples.append({"sequence": int(path.stem), "messages": len(snapshot.messages),
                            "source_bytes": path.stat().st_size,
                            "ms": (time.perf_counter() - start) * 1000})
            if index % 20 == 0 or index + 1 == len(paths):
                print(json.dumps({"saved": index + 1, "total": len(paths), "ms": samples[-1]["ms"]}), flush=True)

    asyncio.run(replay())
    digest = hashlib.sha256()
    snapshot_paths = sorted((args.destination / "steps" / run_id / "snapshots").glob("*.json"),
                            key=lambda path: int(path.stem))
    for path in snapshot_paths:
        digest.update(path.read_bytes())
    saved = repo.load_messages(run_id)
    public_digest = hashlib.sha256(json.dumps(saved, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    ws.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({
        "label": args.label, "platform": platform.platform(), "run_id": run_id,
        "source_snapshots": len(paths), "source_bytes": sum(path.stat().st_size for path in paths),
        "samples": samples, "first_save_ms": samples[0]["ms"],
        "steady_median_ms": statistics.median(item["ms"] for item in samples[1:]),
        "last_20_median_ms": statistics.median(item["ms"] for item in samples[-20:]),
        "total_save_ms": sum(item["ms"] for item in samples),
        "snapshots_sha256": digest.hexdigest(), "public_checkpoint_sha256": public_digest,
        "retained_snapshots": len(snapshot_paths),
    }, indent=2), "utf-8")


if __name__ == "__main__":
    main()
