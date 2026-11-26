"""The global model-workshop workspace, a sibling of the Agentic home workspace."""

from __future__ import annotations

from ..core import Settings
from ..db import Workspace

WORKSHOP_NAME = "模型工坊"
DIRECTORIES = ("blobs", "datasets", "annotations", "snapshots", "splits", "runs", "candidates",
               "results", "attachments", "cache")


class ModelOpsWorkspace(Workspace):
    """Opened lazily; never part of the recent-project list and never closed by project switches."""

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.workshop_path = settings.directory / "modelops"

    def ensure(self) -> "ModelOpsWorkspace":
        with self.lock:
            if self.path is not None:
                return self
            existing = (self.workshop_path / "yzpt.db").is_file()
            self.workshop_path.mkdir(parents=True, exist_ok=True)
            self.connect(self.workshop_path)
            self.migrate(existing=existing)
            if not self.list("project"):
                self.add("project", {"name": WORKSHOP_NAME, "code": "MODELOPS", "modelops": True})
            for name in DIRECTORIES:
                (self.workshop_path / name).mkdir(exist_ok=True)
            if existing:
                self.reconcile_interrupted()
            return self
