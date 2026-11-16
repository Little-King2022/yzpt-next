from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from pydantic_ai.workspaces import FileEntry, WorkspaceReadOnlyError, WorkspaceRef
from pydantic_ai_harness.skills import Skills


def resource_root() -> Path:
    # Both source and installed resources/backend/app use this relative relationship.
    return Path(__file__).resolve().parents[3] / "resources"


class NativeSkillWorkspace:
    """A read-only virtual-path adapter for official Harness Skills on Windows.

    This only implements file access to registered skill libraries; generated code runs
    separately through NativeExecutor under the real Windows user permissions.
    """

    def __init__(self, libraries: dict[str, Path]):
        self.libraries = libraries
        self._ref = WorkspaceRef(provider="yzpt-native-skills", id="libraries")

    @property
    def ref(self):
        return self._ref

    async def working_dir(self) -> str:
        return "/"

    def resolve_file(self, virtual: str) -> Path:
        parts = PurePosixPath(virtual).parts
        if parts and parts[0] == "/":
            parts = parts[1:]
        if not parts or parts[0] not in self.libraries or ".." in parts:
            raise FileNotFoundError(virtual)
        root = self.libraries[parts[0]].resolve()
        path = root.joinpath(*parts[1:]).resolve()
        if not path.is_relative_to(root):
            raise FileNotFoundError(virtual)
        return path

    async def read_bytes(self, path: str) -> bytes:
        target = self.resolve_file(path)
        if target.stat().st_size > 1024 * 1024:
            raise ValueError("Skill resource exceeds one MiB")
        return target.read_bytes()

    async def stat(self, path: str) -> FileEntry:
        target = self.resolve_file(path)
        info = target.stat()
        return FileEntry(name=target.name, path=path, is_dir=target.is_dir(), size=info.st_size)

    async def list_dir(self, path: str) -> list[FileEntry]:
        target = self.resolve_file(path)
        return [FileEntry(
            name=item.name, path=path.rstrip("/") + "/" + item.name,
            is_dir=item.is_dir(), size=item.stat().st_size,
        ) for item in sorted(target.iterdir())]

    async def exists(self, path: str) -> bool:
        try:
            return self.resolve_file(path).exists()
        except FileNotFoundError:
            return False

    async def realpath(self, path: str) -> str:
        self.resolve_file(path)
        return str(PurePosixPath(path))

    async def write_bytes(self, path: str, data: bytes) -> None:
        raise WorkspaceReadOnlyError("Skill libraries are read-only")

    async def make_dir(self, path: str) -> None:
        raise WorkspaceReadOnlyError("Skill libraries are read-only")

    async def remove(self, path: str) -> None:
        raise WorkspaceReadOnlyError("Skill libraries are read-only")


async def configured_skills(settings, workspace_root: Path, *, disabled: list[str] | None = None):
    libraries = {"builtin": resource_root() / "agent-skills"}
    user = settings.read().get("agent_skills_directory")
    if user:
        libraries["user"] = Path(user)
    project = workspace_root / ".agent-skills"
    if project.is_dir():
        libraries["project"] = project
    if not libraries["builtin"].is_dir():
        raise FileNotFoundError("内置 Agent 技能资源缺失")
    backend = NativeSkillWorkspace(libraries)
    # Last configured layer wins, with every duplicate retained in the audit manifest.
    ordered = list(reversed(libraries))
    capability = Skills(
        directories=["/" + key for key in ordered], workspace=backend,
        duplicate_names="keep_first", missing_directories="error",
        exclude=disabled or [], unknown_names="skip",
    )
    catalog = await capability.load()
    manifest = []
    for source, folder in libraries.items():
        if not folder.is_dir():
            raise FileNotFoundError("技能目录不存在")
        for package in sorted(folder.iterdir()):
            path = package / "SKILL.md"
            if package.is_dir() and path.is_file():
                manifest.append({
                    "id": package.name, "source": source,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "path": str(path),
                })
    return capability, {"resources": manifest, "loaded": [skill.name for skill in catalog.skills],
                        "conflicts": [str(item) for item in catalog.skipped]}
