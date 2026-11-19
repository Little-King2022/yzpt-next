from __future__ import annotations

from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..agent.office import OfficeDocument, create_office, publish_office
from ..agent.private_paths import is_private_agent_path
from ..core import UserError
from .context import AgentDependencies
from .files import resolve_file_reference


def office_tools() -> FunctionToolset[AgentDependencies]:
    tools = FunctionToolset[AgentDependencies]()

    @tools.tool
    def create_office_document(ctx: RunContext[AgentDependencies], document: OfficeDocument) -> dict:
        """Create and validate a real DOCX, XLSX or PDF; return a persistent conversation artifact.

        Rows must match headers. XLSX values retain types; formula strings start with =.
        Load the matching office Skill first. Structural checks do not prove visual correctness
        or spreadsheet recalculation. Use native Python plus publish_office_document for advanced layouts.
        """
        ctx.deps.check_binding()
        if ctx.deps.read_only:
            raise UserError("只读模式不能生成文档", "read_only", 403)
        for section in document.sections:
            if any(len(row) != len(section.headers) for row in section.rows):
                raise UserError("表格行的列数与表头不一致", "office_columns")
        return create_office(ctx.deps.workspace, ctx.deps.run_id, document)

    @tools.tool
    def publish_office_document(ctx: RunContext[AgentDependencies], path: str) -> dict:
        """Validate and register an existing workspace-relative DOCX/XLSX/PDF after native authoring.

        Do not return a raw path as the deliverable; publishing creates the preview and file actions.
        """
        ctx.deps.check_binding()
        if ctx.deps.read_only:
            raise UserError("只读模式不能登记文档", "read_only", 403)
        root = ctx.deps.workspace.require()
        target = resolve_file_reference(root, path)
        if is_private_agent_path(root / path.replace("\\", "/")) or is_private_agent_path(target):
            raise UserError("内部文件不能登记为文档", "private_agent_file", 403)
        return publish_office(ctx.deps.workspace, ctx.deps.run_id, target)

    return tools
