"""Standalone application repair journal, independent of the replaceable app package.

The supervisor is deliberately a small control plane outside the source paths an
Agent may change.  Product code can evolve; the component that verifies hashes,
applies files atomically and rolls failed candidates back cannot rewrite itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPAIR_ID = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}\Z")
BACKEND_SOURCE_PATH = re.compile(
    r"(?:app/(?:[\w.-]+/)*[\w.-]+|tests/(?:[\w.-]+/)*(?:test_[\w.-]+|conftest))\.py\Z",
    re.ASCII,
)
DESKTOP_SOURCE_PATH = re.compile(
    r"apps/desktop/(?:src|electron)/(?:[\w.-]+/)*[\w.-]+\.(?:ts|vue|css|json)\Z",
    re.ASCII,
)
SKILL_SOURCE_PATH = re.compile(
    r"resources/agent-skills/(?:[\w.-]+/)+[\w.-]+\.(?:md|py|json)\Z",
    re.ASCII,
)
TEST_PATH = re.compile(r"tests/test_\w+\.py(?:::\w+){0,2}\Z", re.ASCII)
TEST_SELECTOR_EXAMPLE = "tests/test_modelops.py or tests/test_modelops.py::test_name"
CHECK_TIMEOUT = 240
HASH = re.compile(r"[a-f0-9]{64}\Z")
RECOVERY_STATES = {"applying", "rollback_failed"}


class RepairError(Exception):
    pass


def digest(value: bytes | None) -> str | None:
    return None if value is None else hashlib.sha256(value).hexdigest()


def write_bytes(path: Path, value: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".repair-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        if path.exists():
            temporary.chmod(path.stat().st_mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path: Path, value: dict) -> None:
    write_bytes(path, json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))


def confined(root: Path, relative: str) -> Path:
    target = root / relative
    if target.resolve() != target or not target.is_relative_to(root):
        raise RepairError("Repair paths cannot traverse links or leave the pending directory.")
    return target


class RepairJournal:
    def __init__(self, backend: Path, config: Path):
        self.backend = backend.resolve()
        self.root = self.backend.parent
        self.directory = confined(config.resolve(), "backend-repairs")

    def source(self, path: str) -> Path:
        path = path.replace("\\", "/")
        if path.startswith("backend/"):
            path = path.removeprefix("backend/")
        if path == "apps/desktop/electron/main/backend.ts":
            raise RepairError("The independent Electron repair launcher cannot modify itself.")
        if BACKEND_SOURCE_PATH.fullmatch(path):
            target = confined(self.backend, path)
        elif DESKTOP_SOURCE_PATH.fullmatch(path) or SKILL_SOURCE_PATH.fullmatch(path):
            target = confined(self.root, path)
        else:
            raise RepairError(
                "Only backend application/tests, desktop src/electron, and Agent Skill source files "
                "can be repaired; the repair supervisor and repository control files are immutable."
            )
        if not target.parent.is_dir() or (target.exists() and (not target.is_file() or target.stat().st_nlink != 1)):
            raise RepairError(f"Invalid source path: {path}")
        return target

    @staticmethod
    def display_path(path: str) -> str:
        path = path.replace("\\", "/")
        return path if path.startswith(("apps/", "resources/")) else f"backend/{path.removeprefix('backend/')}"

    @staticmethod
    def test_selector(item: str) -> str:
        """Accept the spellings an Agent naturally uses for one backend pytest selector."""
        selector = item.strip().replace("\\", "/")
        path, separator, name = selector.partition("::")
        path = path.removeprefix("./").removeprefix("backend/")
        if "/" not in path:
            path = f"tests/{path}"
        return path + separator + name

    def tests(self, tests: list[str], staged: set[str] | None = None) -> list[str]:
        selectors = list(dict.fromkeys(self.test_selector(item) for item in tests))
        staged = staged or set()
        for item in selectors:
            path = item.split("::")[0]
            if not TEST_PATH.fullmatch(item):
                raise RepairError(f"Invalid pytest selector {item!r}; use {TEST_SELECTOR_EXAMPLE}.")
            if not self.source(path).is_file() and path not in staged:
                raise RepairError(f"Test file {path} neither exists nor is staged in this repair.")
        return selectors

    def validate_source(self, path: str, value: bytes) -> None:
        target = self.source(path)
        text = value.decode("utf-8-sig")
        if target.suffix == ".py":
            compile(text, self.display_path(path), "exec", dont_inherit=True)
        elif target.suffix == ".json":
            json.loads(text)

    def entry(self, identifier: str) -> Path:
        if not REPAIR_ID.fullmatch(identifier):
            raise RepairError("Invalid repair identifier.")
        return confined(self.directory, identifier)

    def record(self, identifier: str) -> dict:
        folder = self.entry(identifier)
        try:
            manifest = json.loads(confined(folder, "manifest.json").read_text(encoding="utf-8"))
            status = json.loads(confined(folder, "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RepairError("Repair record is missing or unreadable.") from error
        if manifest.get("id") != identifier or manifest.get("schema") != 1:
            raise RepairError("Unsupported repair record.")
        return manifest | status

    def ids(self):
        if self.directory.is_dir():
            for item in sorted(self.directory.iterdir()):
                if REPAIR_ID.fullmatch(item.name) and item.is_dir() and (item / "status.json").is_file():
                    yield item.name

    def stage(self, identifier: str, metadata: dict, changes: dict[str, tuple[bytes | None, bytes | None]],
              tests: list[str]) -> dict:
        if not changes:
            raise RepairError("The draft has no source changes.")
        tests = self.tests(tests, {path for path, (_, after) in changes.items() if after is not None})
        for path, (before, after) in changes.items():
            if before == after:
                raise RepairError(f"Unchanged source: {path}")
            if self.read(self.source(path)) != before:
                raise RepairError(f"Source changed since the draft was opened: {path}")
            if after is not None:
                self.validate_source(path, after)
        folder = self.entry(identifier)
        folder.mkdir(parents=True, exist_ok=False)
        files = []
        for path, (before, after) in changes.items():
            for name, value in (("before", before), ("after", after)):
                if value is not None:
                    destination = confined(folder, f"{name}/{path}")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    write_bytes(destination, value)
            files.append({"path": path, "before": digest(before), "after": digest(after)})
        restart_scope = "application" if any(
            path.startswith("apps/desktop/electron/") for path in changes
        ) else "backend"
        manifest = metadata | {
            "schema": 1, "id": identifier, "files": files, "tests": tests,
            "restart_scope": restart_scope,
        }
        write_json(folder / "manifest.json", manifest)
        self.status(identifier, "queued")
        return manifest | {"state": "queued"}

    def status(self, identifier: str, state: str, message: str = "") -> None:
        write_json(confined(self.entry(identifier), "status.json"), {"state": state, "message": message})

    @staticmethod
    def read(path: Path) -> bytes | None:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def versions(self, record: dict) -> dict[str, tuple[bytes | None, bytes | None]]:
        folder = self.entry(record["id"])
        result = {}
        for item in record["files"]:
            path = item["path"]
            self.source(path)
            if path in result:
                raise RepairError(f"Duplicate source path: {path}")
            pair = []
            for side in ("before", "after"):
                expected = item[side]
                value = None
                if expected is not None:
                    if not isinstance(expected, str) or not HASH.fullmatch(expected):
                        raise RepairError(f"Invalid content hash: {path}")
                    value = self.read(confined(folder, f"{side}/{path}"))
                    if digest(value) != expected:
                        raise RepairError(f"Repair archive does not match its hash: {path}")
                pair.append(value)
            result[path] = (pair[0], pair[1])
        return result

    def _replace(self, path: str, value: bytes | None) -> None:
        target = self.source(path)
        if value is None:
            target.unlink(missing_ok=True)
        else:
            write_bytes(target, value)
        if target.suffix == ".py":
            # The active interpreter can otherwise accept stale same-size, same-second bytecode.
            from importlib.util import cache_from_source

            cache = Path(cache_from_source(str(target)))
            if cache.parent.resolve() == cache.parent and not cache.is_symlink():
                cache.unlink(missing_ok=True)

    def apply(self, identifier: str) -> None:
        record = self.record(identifier)
        if record["state"] != "queued":
            raise RepairError("Only queued repairs can be applied.")
        versions = self.versions(record)
        for path, (before, after) in versions.items():
            if self.read(self.source(path)) != before:
                raise RepairError(f"Source changed after staging: {path}")
            if after is not None:
                self.validate_source(path, after)
        self.status(identifier, "applying")
        for path, (_, after) in versions.items():
            self._replace(path, after)

    def verify(self, identifier: str) -> None:
        record = self.record(identifier)
        if record["state"] != "applying":
            raise RepairError("The repair is not ready for verification.")
        tests = self.tests(record["tests"])
        changed = {item["path"] for item in record["files"]}
        with tempfile.TemporaryDirectory(prefix="yzpt-repair-check-") as config:
            self._run_checks(identifier, self.checks(tests, changed, self.backend, self.root, config))

    @staticmethod
    def checks(tests: list[str], changed: set[str], backend: Path, root: Path,
               config: str) -> list[tuple[str, list[str], Path, dict[str, str]]]:
        """The verification commands; Agent pre-staging checks run the same ones on an overlay."""
        checks: list[tuple[str, list[str], Path, dict[str, str]]] = []
        if tests:
            environment = {name: value for name, value in os.environ.items()
                           if not name.startswith(("YZPT_", "PYTEST_"))}
            checks.append((
                "Targeted tests",
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests],
                backend,
                environment | {"YZPT_CONFIG": config, "PYTHONUTF8": "1"},
            ))
        if any(path.startswith("apps/desktop/") for path in changed):
            checks.append((
                "Desktop typecheck",
                ["pnpm.cmd" if os.name == "nt" else "pnpm", "--filter", "@yzpt/desktop", "typecheck"],
                root,
                dict(os.environ),
            ))
        return checks

    def _run_checks(
        self, identifier: str, checks: list[tuple[str, list[str], Path, dict[str, str]]],
    ) -> None:
        """Run independent checks concurrently: the application stays offline while they run."""
        if not checks:
            return
        labels = ", ".join(label for label, *_ in checks)
        print(f"YZPT_REPAIR_CHECKS={labels}", flush=True)
        with ThreadPoolExecutor(max_workers=len(checks)) as pool:
            results = list(pool.map(self._run_check, checks))
        failures = [message for message in results if message]
        if failures:
            message = "\n\n".join(failures)
            self.status(identifier, "applying", message)
            raise RepairError(message)

    @classmethod
    def _run_check(cls, check: tuple[str, list[str], Path, dict[str, str]]) -> str | None:
        passed, output = cls.execute(check)
        return None if passed else output

    @staticmethod
    def execute(check: tuple[str, list[str], Path, dict[str, str]], tail: int = 4000) -> tuple[bool, str]:
        """Run one check; return whether it passed and the tail of its combined output."""
        label, command, cwd, environment = check
        try:
            result = subprocess.run(
                command, cwd=cwd, env=environment, timeout=CHECK_TIMEOUT,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"{label} timed out after {CHECK_TIMEOUT} s."
        except OSError as error:
            return False, f"{label} could not start: {error}"
        if result.returncode:
            return False, f"{label} failed.\n" + result.stdout[-tail:]
        return True, result.stdout[-min(tail, 600):]

    def commit(self, identifier: str) -> None:
        record = self.record(identifier)
        if record["state"] != "applying":
            raise RepairError("The repair is not ready to commit.")
        for path, (_, after) in self.versions(record).items():
            if self.read(self.source(path)) != after:
                raise RepairError(f"Source changed before verification completed: {path}")
        self.status(identifier, "applied")

    def rollback(self, identifier: str, message: str = "") -> None:
        record = self.record(identifier)
        if record["state"] in {"rolled_back", "rejected"}:
            return
        if record["state"] == "queued":
            self.reject(identifier)
            return
        if record["state"] not in RECOVERY_STATES:
            raise RepairError("An applied repair must be reverted as a new transaction.")
        try:
            restore = {}
            for path, (before, after) in self.versions(record).items():
                current = self.read(self.source(path))
                if current == before:
                    continue
                if current != after:
                    raise RepairError(f"Source changed outside the repair; preserve the external edit: {path}")
                restore[path] = before
            for path, before in restore.items():
                self._replace(path, before)
        except (RepairError, OSError) as error:
            self.status(identifier, "rollback_failed", str(error))
            raise
        self.status(identifier, "rolled_back", record.get("message") or message.strip()[:4000]
                    or "Candidate failed verification or was interrupted.")

    def reject(self, identifier: str, message: str = "") -> None:
        if self.record(identifier)["state"] == "queued":
            self.status(identifier, "rejected",
                        message.strip()[:2000] or "The supervisor could not start a safe maintenance window.")

    def recover(self) -> None:
        for identifier in self.ids():
            if self.record(identifier)["state"] in RECOVERY_STATES:
                self.rollback(identifier)


def main() -> int:
    command, *args = sys.argv[1:]
    journal = RepairJournal(Path(__file__).resolve().parent, Path(os.environ["YZPT_CONFIG"]))
    try:
        if command == "pending":
            for identifier in journal.ids():
                if journal.record(identifier)["state"] == "queued":
                    print(identifier)
        elif command == "recover":
            journal.recover()
        elif command in {"reject", "rollback"} and len(args) in {1, 2}:
            getattr(journal, command)(*args)
        elif command in {"apply", "verify", "commit"} and len(args) == 1:
            getattr(journal, command)(args[0])
        else:
            raise RepairError("Unsupported repair supervisor command.")
    except (RepairError, OSError, SyntaxError, ValueError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
