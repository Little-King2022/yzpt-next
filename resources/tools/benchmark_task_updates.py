"""Compare individual task views and conditional batches on an isolated real workspace."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--conversation", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from sqlalchemy import event

    from app.agent.repository import AgentRepository, visible_runs
    from app.agent.tasks import TaskBatchRequest, batch_tasks, run_tasks
    from app.core import Settings
    from app.db import Workspace

    if args.output.exists():
        raise FileExistsError(args.output)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    ws = Workspace(Settings(args.output.parent / "task-benchmark-settings"))
    ws.connect(args.workspace.resolve())
    repository = AgentRepository(ws)
    with ws.session() as session:
        identifiers = [run["id"] for run in visible_runs(repository.root_runs(args.conversation, session))]
    groups = [identifiers[index:index + 100] for index in range(0, len(identifiers), 100)]
    query_count = 0

    def counted(*_):
        nonlocal query_count
        query_count += 1

    event.listen(ws.engine, "before_cursor_execute", counted)
    versions = {}

    def original():
        return {identifier: [task.model_dump(mode="json") for task in run_tasks(repository, identifier)]
                for identifier in identifiers}

    def batched(conditional: bool):
        values = []
        for group in groups:
            result = batch_tasks(repository, TaskBatchRequest(
                run_ids=group, versions={key: versions[key] for key in group if key in versions}
                if conditional else {},
            ))
            values.extend(item.model_dump(mode="json") for item in result.runs)
        return values

    reference = original()
    first = batched(False)
    assert {item["run_id"]: item["tasks"] for item in first} == reference, "Task projection changed"
    versions = {item["run_id"]: item["version"] for item in first}
    unchanged = batched(True)
    assert all(not item["changed"] and item["tasks"] is None for item in unchanged)
    samples = {kind: [] for kind in ("individual", "batch_full", "batch_unchanged")}
    operations = {"individual": original, "batch_full": lambda: batched(False),
                  "batch_unchanged": lambda: batched(True)}
    try:
        for round_ in range(args.repeats):
            order = list(operations)
            if round_ % 2:
                order.reverse()
            for kind in order:
                query_count = 0
                started = time.perf_counter()
                value = operations[kind]()
                encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
                elapsed = (time.perf_counter() - started) * 1000
                if kind == "individual":
                    assert value == reference
                elif kind == "batch_full":
                    assert {item["run_id"]: item["tasks"] for item in value} == reference
                else:
                    assert all(not item["changed"] and item["tasks"] is None for item in value)
                samples[kind].append({"ms": elapsed, "sql_statements": query_count, "payload_bytes": len(encoded)})
        report = {"boundary": "task query/projection/JSON serialization; excludes HTTP and panel rendering",
                  "conversation": args.conversation, "runs": len(identifiers),
                  "task_rows": sum(len(tasks) for tasks in reference.values()),
                  "equivalent": True,
                  "output_sha256": hashlib.sha256(json.dumps(reference, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                  "requests_per_refresh": {"individual": len(identifiers), "batch": len(groups)},
                  "samples": samples,
                  "medians_ms": {kind: statistics.median(item["ms"] for item in rows) for kind, rows in samples.items()}}
        args.output.write_text(json.dumps(report, indent=2), "utf-8")
        print(json.dumps({key: report[key] for key in ("runs", "task_rows", "equivalent", "medians_ms")}))
    finally:
        event.remove(ws.engine, "before_cursor_execute", counted)
        ws.close()


if __name__ == "__main__":
    main()
