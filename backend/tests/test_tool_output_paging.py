"""Exercise actual Harness spilling and filtered retrieval, not a replacement reader."""

import json
import re

from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from app.agent.tool_output import tool_output_limits


def test_nested_history_spill_search_returns_evidence_not_entire_history(tmp_path):
    payload = {"conversation_id": "fixture", "turns": [
        {"run_id": str(index), "answer": "Ordinary visible analysis. " * 10} for index in range(500)]}
    payload["turns"][-1]["answer"] = "TARGET-EVIDENCE: group_a versus group_b, p=0.3"
    retrieved = []

    def model(messages, _info):
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not returns:
            return ModelResponse(parts=[ToolCallPart("history", {}, tool_call_id="history-call")])
        latest = returns[-1]
        if latest.tool_name == "history":
            handle = re.search(r"stored to handle '([^']+)'", str(latest.content)).group(1)
            return ModelResponse(parts=[ToolCallPart("read_tool_result", {
                "handle": handle, "pattern": "TARGET-EVIDENCE", "limit": 2}, tool_call_id="read-call")])
        retrieved.append(str(latest.content))
        return ModelResponse(parts=[TextPart("Evidence checked")])

    agent = Agent(FunctionModel(model), capabilities=[tool_output_limits(tmp_path)])

    @agent.tool_plain
    def history() -> dict:
        return payload

    assert agent.run_sync("Read the exact evidence").output == "Evidence checked"
    assert len(retrieved) == 1 and len(retrieved[0]) < 300
    assert "group_a versus group_b, p=0.3" in retrieved[0]
    assert "Ordinary visible analysis" not in retrieved[0]
    stored = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert any(json.loads(path.read_text("utf-8")) == payload for path in stored)
