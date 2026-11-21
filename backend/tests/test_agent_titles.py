import asyncio
import time

import pytest
from pydantic_ai.exceptions import OutputTokenLimitExceeded
from pydantic_ai.messages import ModelResponse, TextPart, ThinkingPart
from pydantic_ai.models.function import FunctionModel

from app.agent.titles import generate_title
from app.core import UserError


@pytest.mark.parametrize("partial_title", [False, True])
def test_title_retries_output_token_exhaustion(partial_title):
    budgets = []

    def respond(_messages, info):
        budgets.append(info.model_settings["max_tokens"])
        if len(budgets) == 1:
            parts = [ThinkingPart("标题生成中")]
            if partial_title:
                parts.append(TextPart("影像名"))
            return ModelResponse(parts=parts, finish_reason="length")
        return ModelResponse(parts=[TextPart("“观测影像批量命名。”")], finish_reason="stop")

    result = asyncio.run(generate_title(
        FunctionModel(respond), "给各期观测影像名称补上 RGB 和 DSM 标签", None,
    ))
    assert result == "观测影像批量命名"
    assert budgets == [1024, 4096]


def test_title_gives_up_after_one_retry():
    budgets = []

    def respond(_messages, info):
        budgets.append(info.model_settings["max_tokens"])
        return ModelResponse(parts=[ThinkingPart("标题生成中")], finish_reason="length")

    with pytest.raises(OutputTokenLimitExceeded):
        asyncio.run(generate_title(FunctionModel(respond), "命名会话", None))
    assert budgets == [1024, 4096]


def test_regenerate_historical_title_after_reopening_publishes_session_update(client):
    runtime = client.app.state.agent_runtime
    run = runtime.repository.create_run("title-old", {"prompt": "核对观测影像标签"}, {})
    runtime.repository.update_run(run["id"], status="completed")
    path = str(runtime.ws.require())
    client.post("/api/v1/workspace/close").raise_for_status()
    client.post("/api/v1/workspace/open", json={"path": path}).raise_for_status()
    assert runtime.ws.epoch != run["workspace_epoch"]
    with pytest.raises(UserError, match="运行所属项目上下文已失效"):
        runtime.repository.append_event(run["id"], "test.stale_run", {})
    runtime.model_factory = lambda _: FunctionModel(
        lambda _messages, _info: ModelResponse(parts=[TextPart("核对影像标签")])
    )
    session_id = run["conversation_id"]
    response = client.post(f"/api/v1/agent/sessions/{session_id}/title:generate")
    assert response.status_code == 202 and response.json() == {"scheduled": True, "session": None}

    def updates():
        return [event["data"] for event in client.app.state.events.after(0)
                if event["event"] == "session.updated" and event["data"]["id"] == session_id]

    deadline = time.monotonic() + 5
    while not (published := updates()) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(published) == 1
    assert published[0]["title"] == "核对影像标签"
    assert published[0]["title_source"] == "auto"
    assert runtime.titles.conversations.get(session_id) == published[0]
    assert runtime.repository.get_run(run["id"]) == run | {"status": "completed"}


def test_manual_title_revision_and_workspace_binding_are_kept(client):
    runtime = client.app.state.agent_runtime
    run = runtime.repository.create_run("title-manual", {"prompt": "核对观测影像"}, {})
    session_id = run["conversation_id"]
    url = f"/api/v1/agent/sessions/{session_id}"
    original = client.patch(url, json={"title": "手工标题"}).json()
    revised = client.patch(url, json={"title": "我的新标题"}).json()
    conversations = runtime.titles.conversations
    assert conversations.set_generated_title(
        session_id, "生成标题", workspace_epoch=runtime.ws.epoch,
        manual_revision=original["updated_at"],
    ) is None
    with pytest.raises(UserError, match="会话所属项目已切换"):
        conversations.set_generated_title(
            session_id, "生成标题", workspace_epoch="old-binding",
            manual_revision=revised["updated_at"],
        )
    assert conversations.get(session_id) == revised
    generated = conversations.set_generated_title(
        session_id, "生成标题", workspace_epoch=runtime.ws.epoch,
        manual_revision=revised["updated_at"],
    )
    assert generated["title"] == "生成标题" and generated["title_source"] == "auto"
