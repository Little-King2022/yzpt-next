"""Conversation-scoped, lossless tool overflow with useful line-level retrieval."""

from pathlib import Path

from pydantic_ai_harness.tool_output_limits import LocalFileStore, ToolOutputLimits, indented_json


def tool_output_limits(directory: Path) -> ToolOutputLimits:
    # Compact JSON makes a whole conversation one matching line. Use the Harness preset
    # so its existing read_tool_result pagination/search can isolate actual evidence.
    return ToolOutputLimits(store=LocalFileStore(base_dir=directory), serializer=indented_json)
