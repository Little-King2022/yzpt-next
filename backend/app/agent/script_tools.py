"""Project-scoped, versioned Python helpers executed by the native supervisor."""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..capabilities.context import AgentDependencies
from ..core import UserError, inside, now, sqlite_readonly_uri, uid
from ..db import Workspace
from .artifacts import artifact_preview, artifact_view, register_file
from .native import NativeExecutionRequest, NativeExecutionResult, NativeExecutor

INLINE_RESULT_BYTES = 8192


class ScriptToolMetadata(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")
    description: str = Field(min_length=5, max_length=1000)
    example_parameters: dict[str, Any] = Field(default_factory=dict)
    display_name: str = Field(default="", max_length=80)


class ScriptToolDefinition(ScriptToolMetadata):
    source: str


class ScriptToolRegistration(ScriptToolMetadata):
    source: str | None = Field(default=None, description="Inline source for a small helper.")
    source_path: str | None = Field(default=None, description="Relative path in the code draft workspace.")
    source_sha256: str | None = Field(
        default=None, pattern=r"^(?:[0-9a-f]{12}|[0-9a-f]{64})$",
        description="Use the hash from the latest code read or edit to publish that exact draft.",
    )


def _execution_diagnostic(
    result: NativeExecutionResult, source: Path,
) -> dict[str, str | int] | None:
    if result.state == "timed_out":
        return {"code": "timeout", "message": "脚本验证超时，请缩小示例范围或使用持久作业"}
    if result.state != "succeeded":
        stderr = (result.stderr.preview if result.stderr else "").strip().splitlines()
        detail = result.error or (stderr[-1] if stderr else f"进程退出码 {result.exit_code}")
        # Full logs remain in the executable record even when a diagnostic is long.
        location = re.findall(rf'File "{re.escape(str(source))}", line (\d+)', "\n".join(stderr))
        where = f"（{source.name}:{location[-1]}）" if location else ""
        diagnostic: dict[str, str | int] = {
            "code": "execution_failed", "message": f"脚本执行失败{where}：{detail[:500]}",
        }
        if location:
            diagnostic.update(filename=source.name, line=int(location[-1]))
        return diagnostic
    if result.stdout and (result.stdout.truncated or result.stdout.preview.strip()):
        return {
            "code": "unexpected_stdout",
            "message": "脚本向 stdout 写入了文本，请直接返回 JSON 数据，诊断日志可写入 stderr",
        }
    return None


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

    def read_source(self, record: dict) -> tuple[Path, bytes]:
        source = inside(self.ws.require(), record["source_path"])
        if not source.is_file():
            raise ModelRetry("脚本文件已移动或删除，请重新登记")
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != record["source_sha256"]:
            raise ModelRetry("脚本工具内容与登记版本不一致，请重新验证并登记")
        return source, raw

    async def execute(self, deps: AgentDependencies, record: dict, parameters: dict, *, run_id: str) -> dict:
        deps.check_binding()
        if deps.read_only:
            raise ModelRetry("只读模式未开放原生脚本执行")
        root = self.ws.require()
        source, _ = self.read_source(record)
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
        script = r"""import hashlib, json, runpy, sys
from pathlib import Path
envelope = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
source = Path(envelope['source_path'])
if hashlib.sha256(source.read_bytes()).hexdigest() != envelope['source_sha256']:
    raise RuntimeError('Script version mismatch')
module = runpy.run_path(str(source))
result = module['run'](envelope['parameters'], envelope['context'])
target = Path(__file__).with_name('result.json')
temporary = target.with_suffix('.tmp')
try:
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)
    temporary.replace(target)
finally:
    temporary.unlink(missing_ok=True)
"""
        result = await NativeExecutor(root).execute_async(NativeExecutionRequest(
            run_id=run_id, script=script, argv=[str(envelope)], timeout_seconds=30,
            output_limit_bytes=4096,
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
        output_artifact = None
        diagnostic = _execution_diagnostic(result, source)
        if diagnostic is None:
            # Only the managed runner creates this file, after the complete JSON is encoded.
            # The transcript size is independent of whether the script produced a valid result.
            output_path = inside(root, result.manifest_ref).with_name("result.json")
            if not output_path.is_file():
                diagnostic = {"code": "missing_json", "message": "脚本结束时没有返回 JSON 结果"}
            else:
                output_artifact = register_file(self.ws, run_id, output_path, "script_output")
                artifacts.append(output_artifact["id"])
                if output_artifact["size_bytes"] <= INLINE_RESULT_BYTES:
                    output = json.loads(output_path.read_text(encoding="utf-8"))
        return {
            "name": record["name"], "version": record["version"], "validated": diagnostic is None,
            "output": output, "execution": result.model_dump(mode="json"), "artifact_ids": artifacts,
            "output_artifact": output_artifact, "diagnostic": diagnostic,
        }

    async def register(
        self, deps: AgentDependencies, definition: ScriptToolDefinition, *, run_id: str,
        draft_path: str | None = None,
    ) -> dict:
        deps.check_binding()
        if deps.read_only:
            raise ModelRetry("只读模式未开放脚本登记")
        filename = draft_path or f"{definition.name}.py"
        try:
            raw = definition.source.encode("utf-8")
            tree = ast.parse(raw, filename=filename)
            compile(tree, filename, "exec", dont_inherit=True)
        except SyntaxError as error:
            location = f"{filename}:{error.lineno or 1}:{error.offset or 1}"
            raise ModelRetry(f"Python 语法错误（{location}）：{error.msg}") from error
        except ValueError as error:
            raise ModelRetry(f"Python 源码无效（{filename}）：{error}") from error
        if not any(isinstance(node, ast.FunctionDef) and node.name == "run" for node in tree.body):
            raise ModelRetry("脚本须定义 run(parameters, context) 并返回 JSON 可序列化结果")
        digest = hashlib.sha256(raw).hexdigest()
        # Immutable content addressing also makes retries and concurrent registrations converge.
        relative = f".agent-tools/{definition.name}/{digest}/{definition.name}.py"
        source = inside(self.ws.require(), relative)
        with self.ws.lock:
            deps.check_binding()
            source.parent.mkdir(parents=True, exist_ok=True)
            if source.exists():
                if source.read_bytes() != raw:
                    raise ModelRetry("已存储的脚本版本损坏，请使用新版本名称")
            else:
                temporary = source.with_name(f".{source.name}.{uid()}.tmp")
                try:
                    temporary.write_bytes(raw)
                    temporary.replace(source)
                finally:
                    temporary.unlink(missing_ok=True)
        record = {
            "name": definition.name, "description": definition.description, "version": digest,
            "source_sha256": digest, "source_path": relative,
            "example_parameters": definition.example_parameters,
            "display_name": definition.display_name,
        }
        result = await self.execute(deps, record, definition.example_parameters, run_id=run_id)
        if not result["validated"]:
            return result | {"registered": False, "message": result["diagnostic"]["message"]}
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
    tools = FunctionToolset[AgentDependencies](max_retries=2)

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
                      "Return JSON-serializable data; no stdout logging; stderr is available for diagnostics",
                      "Large JSON results are saved in full; page through them with read_script_output",
                      "Native execution is not a security sandbox; validation proves execution only"],
        }

    @tools.tool
    def list_script_tools(ctx: RunContext[AgentDependencies], offset: int = 0) -> list[dict]:
        """Discover successful, project-persistent script versions from earlier conversations."""
        ctx.deps.check_binding()
        return ScriptToolRegistry(ctx.deps.workspace).catalog(offset=offset)

    @tools.tool
    def draft_script_tool(
        ctx: RunContext[AgentDependencies], name: str, version: str | None = None,
        path: str | None = None,
    ) -> dict:
        """Copy an existing immutable script version into a Python draft for local edits."""
        from .code_workspace import seed_code_draft

        ctx.deps.check_binding()
        registry = ScriptToolRegistry(ctx.deps.workspace)
        _, raw = registry.read_source(registry.get(name, version))
        draft = seed_code_draft(ctx.deps, path or f"{name}.py", raw.decode("utf-8"))
        return draft.model_dump(mode="json", exclude={"source"})

    @tools.tool
    async def register_script_tool(ctx: RunContext[AgentDependencies], definition: ScriptToolRegistration) -> dict:
        """Validate an example and publish a reusable read-only Python helper on success.

        For iterative edits, use code_workspace to write and check a Python draft, then pass
        definition.source_path and its source_sha256. You can supply definition.source inline
        instead for a short helper. Return data from run(parameters, context), not stdout logs.
        """
        from .code_workspace import read_code_draft

        ctx.deps.check_binding()
        if ctx.deps.read_only:
            raise ModelRetry("只读模式未开放脚本登记")
        if definition.source_path is not None and definition.source is None:
            source = read_code_draft(ctx.deps, definition.source_path, definition.source_sha256)
        elif (definition.source_path is None and definition.source is not None
              and definition.source_sha256 is None):
            source = definition.source
        else:
            raise ModelRetry("请提供 source_path 和可选的 source_sha256，或单独提供 source")
        try:
            tool_definition = ScriptToolDefinition(
                **definition.model_dump(exclude={"source", "source_path", "source_sha256"}),
                source=source,
            )
            result = await ScriptToolRegistry(ctx.deps.workspace).register(
                ctx.deps, tool_definition, run_id=ctx.run_id or ctx.deps.run_id,
                draft_path=definition.source_path,
            )
        except UserError as error:
            raise ModelRetry(error.title) from error
        if not result["registered"]:
            guidance = (
                "请局部修正草稿，并用最新源码哈希重新验证"
                if definition.source_path is not None else "请修正代码或示例参数后重试"
            )
            raise ModelRetry(f"{result['message']}。{guidance}")
        return result

    @tools.tool
    async def run_script_tool(ctx: RunContext[AgentDependencies], name: str,
                              parameters: dict[str, Any], version: str | None = None) -> dict:
        """Run a previously validated script version with fresh inputs and retain execution evidence."""
        registry = ScriptToolRegistry(ctx.deps.workspace)
        return await registry.execute(ctx.deps, registry.get(name, version), parameters,
                                      run_id=ctx.run_id or ctx.deps.run_id)

    @tools.tool
    def read_script_output(
        ctx: RunContext[AgentDependencies], artifact_id: str, offset: int = 0,
        limit: int = Field(default=4096, ge=4, le=8192),
    ) -> dict:
        """Page through full JSON from output_artifact.id. Use next_offset for the next page."""
        ctx.deps.check_binding()
        workspace = ctx.deps.workspace
        if artifact_view(workspace, artifact_id).kind != "script_output":
            raise ModelRetry("请使用脚本执行返回的 output_artifact.id")
        return artifact_preview(workspace, artifact_id, offset, limit).model_dump(mode="json")

    return tools
