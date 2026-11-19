"""Project-scoped, versioned Python helpers executed by the native supervisor."""

from __future__ import annotations

import ast
import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..capabilities.context import AgentDependencies
from ..core import UserError, inside, now, sqlite_readonly_uri, uid
from ..db import Workspace
from .artifacts import register_file
from .native import NativeExecutionRequest, NativeExecutor


class ScriptToolDefinition(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    description: str = Field(min_length=5, max_length=1000)
    source: str = Field(min_length=10, max_length=60000)
    example_parameters: dict[str, Any] = Field(default_factory=dict)
    display_name: str = Field(default="", max_length=80)


class ScriptToolRegistry:
    def __init__(self, workspace: Workspace) -> None:
        self.ws = workspace

    def catalog(self, *, offset: int = 0, limit: int = 50) -> list[dict]:
        records = sorted((row for row in self.ws.list("agent_script_tool") if row["data"].get("enabled", True)), key=lambda row: row["updated_at"], reverse=True)
        return [{key: row["data"][key] for key in (
            "name", "version", "description", "source_sha256", "validated_at", "example_parameters",
        )} for row in records[max(0, offset):max(0, offset) + limit]]

    def get(self, name: str, version: str | None = None) -> dict:
        matches = [row["data"] for row in self.ws.list("agent_script_tool")
                   if row["data"]["name"] == name and (version is None or row["data"]["version"] == version)]
        if not matches:
            raise ModelRetry("项目中没有该版本的脚本工具，请先查看工具目录")
        record = max(matches, key=lambda row: row["validated_at"])
        if not record.get("enabled", True):
            raise ModelRetry("该脚本工具已停用")
        return record

    def migrate_filenames(self) -> None:
        """Copy legacy sources to readable immutable paths; preserve old artifact references."""
        with self.ws.lock:
            for row in self.ws.list("agent_script_tool"):
                record = row["data"]
                relative = f".agent-tools/{record['name']}/{record['version']}/{record['name']}.py"
                if record["source_path"] == relative:
                    continue
                old = inside(self.ws.require(), record["source_path"])
                if not old.is_file() or hashlib.sha256(old.read_bytes()).hexdigest() != record["source_sha256"]:
                    continue
                target = inside(self.ws.require(), relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    with target.open("xb") as stream:
                        stream.write(old.read_bytes())
                if hashlib.sha256(target.read_bytes()).hexdigest() == record["source_sha256"]:
                    self.ws.update("agent_script_tool", row["id"], {"source_path": relative})

    async def execute(self, deps: AgentDependencies, record: dict, parameters: dict, *, run_id: str) -> dict:
        deps.check_binding()
        if deps.read_only:
            raise ModelRetry("只读模式未开放原生脚本执行")
        root = self.ws.require()
        source = inside(root, record["source_path"])
        if hashlib.sha256(source.read_bytes()).hexdigest() != record["source_sha256"]:
            raise ModelRetry("脚本工具内容与登记版本不一致，请重新验证并登记")
        # An archived input envelope, not shell interpolation, carries Unicode paths/parameters.
        envelope = root / "results" / "agent" / run_id / "script-inputs" / (uid() + ".json")
        envelope.parent.mkdir(parents=True, exist_ok=True)
        envelope.write_text(json.dumps({
            "source_path": str(source), "source_sha256": record["source_sha256"],
            "parameters": parameters,
            "context": {
                "workspace_path": str(root), "observation_id": deps.observation_id,
                "database_uri": sqlite_readonly_uri(root / "yzpt.db"),
            },
        }, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        script = """import hashlib, json, runpy, sys
from pathlib import Path
envelope = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
source = Path(envelope['source_path'])
if hashlib.sha256(source.read_bytes()).hexdigest() != envelope['source_sha256']:
    raise RuntimeError('Script version mismatch')
module = runpy.run_path(str(source))
result = module['run'](envelope['parameters'], envelope['context'])
print(json.dumps(result, ensure_ascii=False, allow_nan=False))
"""
        result = await NativeExecutor(root).execute_async(NativeExecutionRequest(
            run_id=run_id, script=script, argv=[str(envelope)], timeout_seconds=30,
            output_limit_bytes=32768,
        ))
        deps.check_binding()
        references = [(source, "script_tool"), (envelope, "script_parameters")]
        for relative, kind in ((result.script_ref, "script"), (result.manifest_ref, "execution_manifest"),
                               (result.stdout.path if result.stdout else None, "stdout"),
                               (result.stderr.path if result.stderr else None, "stderr")):
            if relative:
                references.append((root / relative, kind))
        artifacts = [register_file(self.ws, run_id, path, kind)["id"] for path, kind in references]
        output = None
        valid = result.state == "succeeded" and result.stdout is not None and not result.stdout.truncated
        if valid:
            try:
                output = json.loads(result.stdout.preview)
            except ValueError:
                valid = False
        return {
            "name": record["name"], "version": record["version"], "validated": valid,
            "output": output, "execution": result.model_dump(mode="json"), "artifact_ids": artifacts,
        }

    async def register(self, deps: AgentDependencies, definition: ScriptToolDefinition, *, run_id: str) -> dict:
        deps.check_binding()
        if deps.read_only:
            raise ModelRetry("只读模式未开放脚本登记")
        try:
            tree = ast.parse(definition.source)
            compile(tree, "<script-tool>", "exec")
        except (SyntaxError, ValueError) as error:
            raise ModelRetry("Python 脚本语法无效，请修正后重试") from error
        if not any(isinstance(node, ast.FunctionDef) and node.name == "run" for node in tree.body):
            raise ModelRetry("脚本须定义 run(parameters, context) 并返回 JSON 可序列化结果")
        raw = definition.source.encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        # Immutable content addressing also makes retries and concurrent registrations converge.
        relative = f".agent-tools/{definition.name}/{digest}/{definition.name}.py"
        source = inside(self.ws.require(), relative)
        source.parent.mkdir(parents=True, exist_ok=True)
        try:
            with source.open("xb") as stream:
                stream.write(raw)
        except FileExistsError:
            if source.read_bytes() != raw:
                raise ModelRetry("已存储的脚本版本损坏，请使用新版本名称") from None
        record = {
            "name": definition.name, "description": definition.description, "version": digest,
            "source_sha256": digest, "source_path": relative,
            "example_parameters": definition.example_parameters,
            "display_name": definition.display_name,
        }
        result = await self.execute(deps, record, definition.example_parameters, run_id=run_id)
        if not result["validated"]:
            return result | {"registered": False, "message": "脚本验证未通过，未纳入工具目录"}
        with self.ws.lock:
            deps.check_binding()
            versions = [row for row in self.ws.list("agent_script_tool") if row["data"]["name"] == definition.name]
            enabled = max(versions, key=lambda row: row["data"]["validated_at"])["data"].get("enabled", True) if versions else True
            existing = next((row for row in versions
                             if row["data"]["name"] == definition.name and row["data"]["version"] == digest), None)
            if not existing:
                self.ws.add("agent_script_tool", {"name": definition.name, **record,
                    "validated_at": now(), "validation_run_id": run_id,
                    "validation_execution_id": result["execution"]["execution_id"],
                    "validation_manifest": result["execution"]["manifest_ref"],
                    "enabled": enabled,
                })
            else:
                self.ws.update("agent_script_tool", existing["id"], {
                    "description": definition.description, "display_name": definition.display_name,
                    "example_parameters": definition.example_parameters,
                })
        return result | {"registered": True}


def script_tools() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def read_script_tool_contract(ctx: RunContext[AgentDependencies]) -> dict:
        """Read the exact Python entrypoint and authoritative business database schema before authoring."""
        ctx.deps.check_binding()
        return {
            "naming": "Use a descriptive business snake_case name, e.g. query_experiment_name or summarize_plot_traits; never a hash or UUID. The source filename is <name>.py; version hashes are separate metadata. Optional display_name is a short Chinese label.",
            "entrypoint": "def run(parameters: dict, context: dict): return JSON_serializable_result",
            "context_keys": ["workspace_path", "observation_id", "database_uri"],
            "database_access": "sqlite3.connect(context['database_uri'], uri=True); use query_only=ON; parameterize SQL",
            "tables": {
                "plot": ["id", "observation_id", "field_id", "plot_code", "plot_seq", "geom (JSON)",
                         "crs", "data (JSON attributes)", "created_at", "updated_at"],
                "entity": ["id", "kind", "parent_id", "code", "name", "data (JSON)", "created_at",
                           "updated_at", "deleted_at (exclude non-null)"],
            },
            "entity_kinds": ["project", "experiment", "field", "observation", "dataset", "sensor"],
            "relationships": {
                "project": "One project per database; project and experiments are workspace-level entities",
                "experiment.parent_id": "project.id",
                "observation.parent_id": "experiment.id",
                "field.parent_id": "observation.id",
                "dataset.parent_id": "observation.id",
                "observation.data.sensor_profile_id": "entity.id where kind='sensor'",
                "plot.observation_id": "observation.id", "plot.field_id": "field.id",
            },
            "rules": ["Read business metadata only; exclude deleted entities and their plots",
                      "No database writes; mutations go through domain tools and versioned proposals",
                      "Do not query Agent records, checkpoints, credentials or application settings",
                      "Use fresh parameters/current context, never hard-code an answer or observation",
                      "Return bounded JSON; no stdout logging; stderr is available for diagnostics",
                      "Native execution is not a security sandbox; validation proves execution only"],
        }

    @tools.tool
    def list_script_tools(ctx: RunContext[AgentDependencies], offset: int = 0) -> list[dict]:
        """Discover successful, project-persistent script versions from earlier conversations."""
        ctx.deps.check_binding()
        return ScriptToolRegistry(ctx.deps.workspace).catalog(offset=offset)

    @tools.tool
    async def register_script_tool(ctx: RunContext[AgentDependencies], definition: ScriptToolDefinition) -> dict:
        """Author a reusable read-only Python query tool, run its example, publish only on success.

        Use when relevant domain reads cannot answer the task. Return an actual JSON result
        from run(parameters, context); no print/logging to stdout. Every version retains evidence.
        """
        try:
            return await ScriptToolRegistry(ctx.deps.workspace).register(
                ctx.deps, definition, run_id=ctx.run_id or ctx.deps.run_id,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    async def run_script_tool(ctx: RunContext[AgentDependencies], name: str,
                              parameters: dict[str, Any], version: str | None = None) -> dict:
        """Run a previously validated script version with fresh inputs and retain execution evidence."""
        registry = ScriptToolRegistry(ctx.deps.workspace)
        return await registry.execute(ctx.deps, registry.get(name, version), parameters,
                                      run_id=ctx.run_id or ctx.deps.run_id)

    return tools
