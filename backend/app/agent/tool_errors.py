"""Return expected tool failures to the model as failed calls."""

import json
from typing import Never

from pydantic import ValidationError
from pydantic_ai import RunContext
from pydantic_ai.capabilities import Hooks
from pydantic_ai.exceptions import ModelRetry, ToolFailed, UnexpectedModelBehavior
from pydantic_ai.messages import ToolCallPart

from ..capabilities.context import AgentDependencies
from ..core import UserError

STALE_WORKSPACE_ERRORS = {"workspace_closed", "workspace_changed", "workspace_epoch_changed"}


def tool_error_hooks() -> Hooks[AgentDependencies]:
    hooks = Hooks[AgentDependencies]()
    fallback_steps: dict[tuple[str, str], int] = {}

    def allow_fallback(ctx: RunContext[AgentDependencies], call: ToolCallPart) -> bool:
        # ToolFailed does not charge a retry. All invalid calls to this tool in the same
        # response receive feedback, but another response cannot repeat the fallback.
        key = (ctx.run_id or ctx.deps.run_id, call.tool_name)
        return fallback_steps.setdefault(key, ctx.run_step) == ctx.run_step

    @hooks.on.tool_validate_error
    async def recover_validation(
        ctx: RunContext[AgentDependencies], *, call: ToolCallPart, error: Exception, **_kwargs: object,
    ) -> Never:
        ctx.deps.check_binding()
        if (not ctx.last_attempt or not isinstance(error, (ValidationError, ModelRetry))
                or not allow_fallback(ctx, call)):
            raise error
        detail: dict[str, object] = {
            "code": "tool_arguments_invalid",
            "error": "工具参数校验未通过，工具未执行。",
            "guidance": "按当前工具定义修正参数，或改用其他工具。无法继续时向用户说明。",
        }
        if isinstance(error, ValidationError):
            detail["issues"] = [
                {"field": ".".join(map(str, item["loc"]))[:160], "type": item["type"]}
                for item in error.errors(include_input=False, include_context=False, include_url=False)[:8]
            ]
        raise ToolFailed(json.dumps(detail, ensure_ascii=False)) from error

    @hooks.on.tool_execute_error
    async def recover(
        ctx: RunContext[AgentDependencies], *, call: ToolCallPart, error: Exception, **_kwargs: object,
    ) -> Never:
        # A stale run must stop before another tool can act on the wrong workspace.
        ctx.deps.check_binding()
        if (isinstance(error, UserError) and 400 <= error.status < 500
                and error.code not in STALE_WORKSPACE_ERRORS):
            code, message = error.code, error.title
            guidance = (
                "核对记录类型和完整 ID，从相关列表重新读取后再选择下一步。"
                if error.status == 404 else "根据错误修正参数或操作。涉及写入时，先核对已保存状态再决定是否重试。"
            )
        elif (isinstance(error, UnexpectedModelBehavior) and isinstance(error.__cause__, ModelRetry)
              and allow_fallback(ctx, call)):
            code, message = "tool_retry_exhausted", error.__cause__.message
            guidance = "请改用其他工具或参数，必要时向用户说明缺少的条件。"
        elif isinstance(error, (FileNotFoundError, NotADirectoryError, IsADirectoryError, PermissionError)):
            code, message = "file_access_failed", "文件或目录不存在、类型不符或无法访问。"
            guidance = "重新查看目录并核对文件引用和访问权限，再选择下一步。"
        else:
            raise error
        raise ToolFailed(json.dumps({"code": code, "error": message, "guidance": guidance},
                                    ensure_ascii=False)) from error

    return hooks
