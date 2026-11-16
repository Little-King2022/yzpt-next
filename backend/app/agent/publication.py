"""Publication recovery retains uncertain files instead of presenting partial results."""

from __future__ import annotations

import json
from pathlib import Path

from app.core import inside, now
from app.db import Workspace


def write_journal(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def recover_publications(workspace: Workspace) -> None:
    root = workspace.require()
    for journal_path in root.glob("results/job-publication/*/publication.json"):
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        if journal["phase"] in {"published", "rolled_back", "unfinished"}:
            continue
        job = workspace.get("job", journal["job_id"])["data"]
        if job.get("publication_state") == "published":
            journal["phase"] = "published"
        else:
            # The DB transaction rolled back. Restore earlier files from owned backups.
            for action in reversed(journal.get("actions", [])):
                backup = inside(root, action["backup"]) if action.get("backup") else None
                destination = Path(action["destination"])
                if not action.get("external"):
                    destination = inside(root, action["destination"])
                if backup and backup.exists():
                    if destination.exists():
                        quarantine = journal_path.parent / ("unfinished-" + destination.name)
                        destination.replace(quarantine)
                    backup.replace(destination)
            # Files without a prior version remain explicitly unregistered, for inspection.
            journal["phase"] = "unfinished"
        journal["recovered_at"] = now()
        write_journal(journal_path, journal)
