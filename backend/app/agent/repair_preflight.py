"""Pre-staging checks of application drafts in a disposable overlay of the checkout.

The overlay copies only the source trees a check reads or a draft writes. Everything else
(virtual environment, node_modules, resources, fixtures) is linked, so a check starts in seconds
and nothing is written into the real checkout. Commands come from the repair supervisor, so a
passing check predicts the supervisor's own verification.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Trees the backend tests import or rewrite; desktop trees are added for a typecheck.
BACKEND_TREES = ("backend/app", "backend/tests", "backend/algorithms", "backend/pyproject.toml",
                 "backend/repair_supervisor.py")
DESKTOP_TREES = ("apps/desktop/src", "apps/desktop/electron")
MANAGED_ROOTS = ("backend/app", "backend/tests", "apps/desktop/src", "apps/desktop/electron",
                 "resources/agent-skills")
SKIPPED = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".git"}
OUTPUT_TAIL = 6000


class OverlayError(Exception):
    pass


def _link(source: Path, target: Path, links: list[Path]) -> None:
    if not source.is_dir():
        shutil.copy2(source, target)
        return
    if os.name == "nt":
        import _winapi

        # A junction needs no privilege and may point to another local volume.
        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source, target_is_directory=True)
    links.append(target)


def _mirror(source: Path, target: Path, copied: set[str], links: list[Path], prefix: str = "") -> None:
    target.mkdir()
    for entry in source.iterdir():
        name = prefix + entry.name
        if entry.name in SKIPPED:
            continue
        destination = target / entry.name
        if name in copied:
            if entry.is_dir():
                shutil.copytree(entry, destination, symlinks=True,
                                ignore=shutil.ignore_patterns(*SKIPPED))
            else:
                shutil.copy2(entry, destination)
        elif any(item.startswith(name + "/") for item in copied):
            if entry.is_symlink() or not entry.is_dir():
                raise OverlayError(f"Cannot mirror linked source tree {name}")
            _mirror(entry, destination, copied, links, name + "/")
        else:
            _link(entry, destination, links)


def _inside(root: Path, path: Path) -> bool:
    real_root = os.path.realpath(root)
    return os.path.commonpath([real_root, os.path.realpath(path)]) == real_root


class Overlay:
    """A temporary checkout copy with drafts written over it; removed on exit."""

    def __init__(self, root: Path, drafts: dict[str, bytes | None], desktop: bool,
                 backend: str = "backend"):
        def located(path: str) -> str:
            # Display paths name the backend "backend/"; the checkout may use another folder.
            return backend + path.removeprefix("backend") if path.startswith("backend/") else path

        self.root = root
        self.drafts = {located(path): value for path, value in drafts.items()}
        self.copied = {located(item) for item in BACKEND_TREES} | (set(DESKTOP_TREES) if desktop else set())
        for path in drafts:
            managed = next((item for item in MANAGED_ROOTS if path.startswith(item + "/")), None)
            if managed is None:
                raise OverlayError(f"Not a managed source path: {path}")
            self.copied.add(located(managed))
        self.links: list[Path] = []
        self.directory: Path | None = None

    def __enter__(self) -> Path:
        self.directory = Path(tempfile.mkdtemp(prefix="yzpt-preflight-"))
        checkout = self.directory / "checkout"
        try:
            _mirror(self.root, checkout, self.copied, self.links)
            for path, value in self.drafts.items():
                target = checkout / path
                # Never write through a link into the real checkout.
                if not _inside(checkout, target.parent):
                    raise OverlayError(f"Draft target leaves the overlay: {path}")
                if value is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_bytes(value)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return checkout

    def __exit__(self, *_exc) -> None:
        if self.directory is None:
            return
        for link in reversed(self.links):
            try:
                # Removes the junction or symlink itself, never the linked tree.
                os.rmdir(link) if os.name == "nt" else link.unlink()
            except OSError:
                pass
        if not any(os.path.lexists(link) for link in self.links):
            shutil.rmtree(self.directory, ignore_errors=True)
        self.directory = None


def run_checks(journal, drafts: dict[str, bytes | None], tests: list[str]) -> dict:
    """Run the supervisor's checks for these drafts (display paths) on an overlay."""
    desktop = any(path.startswith("apps/desktop/") for path in drafts)
    backend = journal.backend.relative_to(journal.root).as_posix()
    with Overlay(journal.root, drafts, desktop, backend) as checkout, \
            tempfile.TemporaryDirectory(prefix="yzpt-preflight-config-") as config:
        checks = journal.checks(tests, set(drafts), checkout / backend, checkout, config)
        if not checks:
            return {"passed": True, "checks": [],
                    "note": "No backend tests were selected and no desktop source changed."}
        with ThreadPoolExecutor(max_workers=len(checks)) as pool:
            results = list(pool.map(lambda check: journal.execute(check, OUTPUT_TAIL), checks))
    entries = [{"label": label, "passed": passed, "output": output.replace(str(checkout), "<checkout>")}
               for (label, *_), (passed, output) in zip(checks, results)]
    return {"passed": all(item["passed"] for item in entries), "checks": entries}
