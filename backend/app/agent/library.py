"""A real inventory and management surface for Harness tools, skills and MCP."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry

from ..capabilities.context import AgentDependencies
from ..core import UserError, inside, now, uid
from .library_state import library_state, set_disabled
from .mcp import MCPConnection
from .script_tools import ScriptToolDefinition, ScriptToolRegistry
from .skills import resource_root


class LibraryEntry(BaseModel):
    id: str
    kind: Literal["builtin", "script", "mcp", "skill"]
    name: str
    title: str
    description: str = ""
    scope: Literal["builtin", "project", "user", "application"]
    enabled: bool = True
    editable: bool = False
    removable: bool = False
    toggleable: bool = True
    revision: str
    version: str | None = None
    path: str | None = None
    source: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    schema_: dict[str, Any] = Field(default_factory=dict, alias="schema")
    connection: MCPConnection | None = None


class LibraryView(BaseModel):
    entries: list[LibraryEntry]
    workspace_id: str


class LibraryChange(BaseModel):
    action: Literal["enable", "disable", "delete"]
    expected_revision: str


class LibraryScriptSave(BaseModel):
    definition: ScriptToolDefinition
    observation_id: str | None = None
    expected_revision: str | None = None


class LibrarySkillSave(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,63}$")
    content: str = Field(min_length=10, max_length=100000)
    expected_revision: str | None = None


class LibraryMCPSave(BaseModel):
    connection: MCPConnection
    expected_revision: str | None = None


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def builtin_tools() -> dict:
    from ..capabilities.compute import compute_tools
    from ..capabilities.context import context_tools
    from ..capabilities.files import file_tools
    from ..capabilities.importing import import_tools
    from ..capabilities.observation_rasters import observation_raster_tools
    from ..capabilities.office import office_tools
    from ..capabilities.ordering import ordering_tools
    from ..capabilities.phenotyping import analysis_tools, phenotyping_tools
    from ..capabilities.proposals import proposal_tools
    from ..capabilities.science_extensions import science_extension_tools
    from .code_workspace import code_file_operations, code_filesystem
    from .script_tools import script_tools
    from .skill_tools import skill_tools
    builtin = {name: tool for factory in (context_tools, compute_tools, file_tools, import_tools, observation_raster_tools, ordering_tools, office_tools, proposal_tools, script_tools, skill_tools, phenotyping_tools, analysis_tools, science_extension_tools)
               for name, tool in factory().tools.items()}
    filesystem = {f"code_{name}": tool for name, tool in code_filesystem().get_toolset().tools.items()}
    return builtin | filesystem | code_file_operations().tools


class ToolLibrary:
    def __init__(self, runtime):
        self.runtime = runtime
        self.ws, self.settings = runtime.ws, runtime.settings

    def entries(self, *, details: bool = False) -> list[LibraryEntry]:
        from .backend_repair import repair_enabled, repair_tools
        from .openui import SurfaceStore, openui_tools

        switches = library_state(self.ws)
        disabled = switches.get("disabled_tools", [])
        entries = []
        # Inventory only reads tool schemas; skill tools build this library without a full runtime.
        surfaces = SurfaceStore(getattr(self.runtime, "repository", None))
        inventory = builtin_tools() | openui_tools(surfaces, getattr(self.runtime, "_agui", None)).tools
        if repair_enabled() and not getattr(self.runtime, "home", False):
            inventory |= repair_tools(self.settings, getattr(self.runtime, "_agui", None)).tools
        for name, tool in inventory.items():
            entries.append(LibraryEntry(
                id="builtin:" + name, kind="builtin", name=name, title=name,
                description=tool.description or "", scope="builtin", enabled=name not in disabled,
                revision=fingerprint([name, name not in disabled]),
                schema=tool.function_schema.json_schema if details else {},
            ))
        for name in ("write_plan", "read_plan", "delegate_task", "load_capability"):
            entries.append(LibraryEntry(id="builtin:" + name, kind="builtin", name=name, title=name,
                scope="builtin", enabled=name not in disabled, toggleable=name != "load_capability",
                revision=fingerprint([name, name not in disabled])))
        latest = {}
        for row in self.ws.list("agent_script_tool"):
            prior = latest.get(row["data"]["name"])
            if prior is None or row["updated_at"] > prior["updated_at"]:
                latest[row["data"]["name"]] = row
        for name, row in latest.items():
            data = row["data"]
            path = inside(self.ws.require(), data["source_path"])
            entries.append(LibraryEntry(id="script:" + name, kind="script", name=name,
                title=data.get("display_name") or name, description=data["description"],
                scope="project", editable=True, removable=True, enabled=data.get("enabled", True),
                revision=fingerprint(row), version=data["version"], path=data["source_path"],
                source=path.read_text(encoding="utf-8") if details and path.is_file() else None,
                parameters=data.get("example_parameters", {}) if details else {}))
        for raw in self.settings.read().get("agent_mcp_connections", []):
            connection = MCPConnection.model_validate(raw)
            entries.append(LibraryEntry(id="mcp:" + connection.id, kind="mcp", name=connection.id,
                title=connection.id, scope="application", enabled=connection.enabled,
                editable=True, removable=True, revision=fingerprint(raw),
                description=connection.url or connection.command or "",
                connection=connection if details else None))
        roots = {"builtin": resource_root() / "agent-skills"}
        user = self.settings.read().get("agent_skills_directory")
        if user:
            roots["user"] = Path(user)
        roots["project"] = self.ws.require() / ".agent-skills"
        for scope, root in roots.items():
            if not root.is_dir():
                continue
            for folder in sorted(root.iterdir()):
                path = folder / "SKILL.md"
                if folder.name.startswith(".") or not path.is_file():
                    continue
                if not path.resolve().is_relative_to(root.resolve()) or path.stat().st_size > 100000:
                    continue
                content = path.read_text(encoding="utf-8")
                try:
                    front = content.split("---", 2)
                    meta = yaml.safe_load(front[1]) if len(front) == 3 else {}
                    meta = meta if isinstance(meta, dict) else {}
                except yaml.YAMLError:
                    meta = {}
                name = str(meta.get("name") or folder.name)
                entries.append(LibraryEntry(id=f"skill:{scope}:{folder.name}", kind="skill", name=name,
                    title=name, description=str(meta.get("description") or ""), scope=scope,
                    editable=scope == "project", removable=scope == "project",
                    enabled=name not in switches.get("disabled_skills", []) and not meta.get("disable-model-invocation", False),
                    revision=fingerprint([content, switches.get("disabled_skills", [])]),
                    path=str(path), source=content if details else None))
        return entries

    def get(self, identifier: str) -> LibraryEntry:
        entry = next((item for item in self.entries(details=True) if item.id == identifier), None)
        if entry is None:
            raise UserError("工具条目不存在", "library_entry_missing", 404)
        return entry

    def check_revision(self, identifier: str, expected: str | None) -> None:
        entry = next((item for item in self.entries() if item.id == identifier), None)
        if (entry is not None and entry.revision != expected) or (entry is None and expected is not None):
            raise UserError("工具信息已更新，请刷新后重试", "library_conflict", 409)

    def change(self, identifier: str, body: LibraryChange) -> None:
        with self.ws.lock:
            self.runtime.require_idle()
            self.check_revision(identifier, body.expected_revision)
            entry = self.get(identifier)
            if body.action == "delete" and not entry.removable:
                raise UserError("该条目不能删除，可停用", "library_read_only", 409)
            if body.action != "delete" and not entry.toggleable:
                raise UserError("该内置能力不能停用", "library_required", 409)
            enabled = body.action == "enable"
            if entry.kind == "builtin":
                set_disabled(self.ws, "disabled_tools", entry.name, not enabled)
            elif entry.kind == "script":
                for row in self.ws.list("agent_script_tool"):
                    if row["data"]["name"] == entry.name:
                        if body.action == "delete":
                            self.ws.delete("agent_script_tool", row["id"])
                        else:
                            self.ws.update("agent_script_tool", row["id"], {"enabled": enabled})
            elif entry.kind == "mcp":
                values = self.settings.read().get("agent_mcp_connections", [])
                values = [value | {"enabled": enabled} if value["id"] == entry.name else value
                          for value in values if body.action != "delete" or value["id"] != entry.name]
                self.settings.write({"agent_mcp_connections": values})
            elif body.action == "delete":
                folder_name = entry.id.split(":", 2)[2]
                folder = inside(self.ws.require(), f".agent-skills/{folder_name}")
                archive = inside(self.ws.require(), f".agent-skills/.deleted/{uid()}/{folder_name}")
                archive.parent.mkdir(parents=True, exist_ok=True)
                folder.rename(archive)
            else:
                set_disabled(self.ws, "disabled_skills", entry.name, not enabled)

    def save_mcp(self, body: LibraryMCPSave) -> LibraryEntry:
        with self.ws.lock:
            self.runtime.require_idle()
            self.check_revision("mcp:" + body.connection.id, body.expected_revision)
            values = self.settings.read().get("agent_mcp_connections", [])
            values = [item for item in values if item["id"] != body.connection.id]
            values.append(body.connection.model_dump(mode="json"))
            self.settings.write({"agent_mcp_connections": values})
            return self.get("mcp:" + body.connection.id)

    def save_skill(self, body: LibrarySkillSave) -> LibraryEntry:
        with self.ws.lock:
            self.runtime.require_idle()
            return self.register_skill(body)

    def register_skill(self, body: LibrarySkillSave) -> LibraryEntry:
        """Shared validated writer; an authorized running Agent may register its own skill.

        The active Harness catalog is a run snapshot; new content loads on the next run.
        GUI writes still require idle, and both paths retain optimistic revision checks.
        """
        with self.ws.lock:
            self.check_revision("skill:project:" + body.name, body.expected_revision)
            try:
                parts = body.content.split("---", 2)
                meta = yaml.safe_load(parts[1]) if body.content.startswith("---\n") and len(parts) == 3 else None
            except yaml.YAMLError:
                meta = None
            if not isinstance(meta, dict) or meta.get("name") != body.name or not isinstance(meta.get("description"), str) or not meta["description"].strip() or len(meta["description"]) > 1024 or not parts[-1].strip():
                raise UserError("技能须包含匹配的 name、description 和正文", "invalid_skill", 422)
            path = inside(self.ws.require(), f".agent-skills/{body.name}/SKILL.md")
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                archive = inside(self.ws.require(), f".agent-skills/.history/{body.name}/{uid()}.md")
                archive.parent.mkdir(parents=True, exist_ok=True)
                archive.write_bytes(path.read_bytes())
            temp = path.with_suffix(".tmp")
            temp.write_text(body.content, encoding="utf-8")
            temp.replace(path)
            return self.get("skill:project:" + body.name)

    async def inspect_mcp(self, identifier: str) -> list[dict]:
        from .mcp import mcp_client_toolsets
        with self.ws.lock:
            self.runtime.require_idle()
            entry = self.get(identifier)
            if not entry.connection:
                raise UserError("该条目不是 MCP 连接", "library_not_mcp", 422)
            binding = self.runtime._binding()
            self.runtime.library_busy = True
        try:
            wrapper = mcp_client_toolsets([entry.connection.model_copy(update={"enabled": True})])[0]
            async with asyncio.timeout(entry.connection.timeout_seconds):
                async with wrapper:
                    tools = await wrapper.wrapped.list_tools()
            self.runtime._check(binding)
            return [{"name": tool.name, "description": tool.description,
                     "input_schema": tool.input_schema} for tool in tools]
        except UserError:
            raise
        except Exception as error:
            raise UserError("无法读取 MCP 工具列表，请检查连接配置", "mcp_discovery_failed", 502) from error
        finally:
            self.runtime.library_busy = False

    async def save_script(self, body: LibraryScriptSave) -> LibraryEntry:
        with self.ws.lock:
            self.runtime.require_idle()
            self.check_revision("script:" + body.definition.name, body.expected_revision)
            binding = self.runtime._binding()
            if body.observation_id:
                self.ws.get("observation", body.observation_id)
            self.runtime.library_busy = True
        run = None
        try:
            run = self.runtime.repository.create_run(uid(), {
                "prompt": "验证工具 · " + (body.definition.display_name or body.definition.name),
                "observation_id": body.observation_id, "context": {},
            }, self.runtime.config.read().model_dump(mode="json"))
            self.runtime.repository.update_run(run["id"], status="running")
            deps = AgentDependencies(self.ws, run["id"], body.observation_id, lambda: self.runtime._check(binding))
            result = await ScriptToolRegistry(self.ws).register(deps, body.definition, run_id=run["id"])
            if not result["registered"]:
                raise UserError(result["message"], "script_validation_failed", 422)
            self.runtime.repository.update_run(run["id"], status="completed", finished_at=now())
            return self.get("script:" + body.definition.name)
        except BaseException as error:
            if run:
                self.runtime.repository.update_run(run["id"], status="failed", finished_at=now(),
                    error_code="script_validation_failed", message="工具验证未完成，执行记录已保留")
            if isinstance(error, ModelRetry):
                raise UserError(str(error), "script_validation_failed", 422) from error
            raise
        finally:
            self.runtime.library_busy = False
