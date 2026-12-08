import json

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, validate_agui

from app.agent.agui import AguiRecorder
from app.agent.persistence import public_history
from app.agent.public_identifiers import PublicIdentifiers
from app.agent.thinking_filter import ThinkingFilter


def test_fragmented_inline_thinking_and_unclosed_tag():
    stream = ThinkingFilter()
    parts = ['前<thi', 'nk>秘密</th', 'ink>后<', 'think>未结束']
    assert ''.join(stream.feed(part) for part in parts) + stream.feed('', final=True) == '前后'
    assert ThinkingFilter().feed('普通 <than 内容', final=True) == '普通 <than 内容'
    assert public_history([ModelResponse(parts=[TextPart('<think>秘密</think>回答')])])[0].parts[0].content == '回答'


def test_recorder_does_not_persist_fragmented_thinking():
    events = []
    recorder = AguiRecorder('thread', 'run', events.append, show_reasoning=False, error_message=lambda: '')
    for event in [
        {'type': 'TEXT_MESSAGE_START', 'messageId': 'm', 'role': 'assistant'},
        *[{'type': 'TEXT_MESSAGE_CONTENT', 'messageId': 'm', 'delta': part}
          for part in ['<th', 'ink>秘密</thi', 'nk>回答']],
        {'type': 'TEXT_MESSAGE_END', 'messageId': 'm'},
    ]:
        recorder.record(event)
    assert '秘密' not in json.dumps(events, ensure_ascii=False)
    assert ''.join(e.get('delta', '') for e in events) == '回答'


def test_inline_thinking_is_hidden_in_stream_and_replay(client, observation):
    configure(client)

    async def script(_messages, _info):
        for part in ['<thi', 'nk>私密推理</th', 'ink>最终回答']:
            yield part

    install_model(client, script)
    response = client.post('/api/v1/agent/runs', json={'request_id': 'inline-think', 'prompt': '你好'})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()['id'])
    assert run['status'] == 'completed'
    events, _ = agui_events(client, run['id'])
    validate_agui(events)
    assert '私密推理' not in json.dumps(events, ensure_ascii=False)
    assert '最终回答' in ''.join(e.get('delta', '') for e in events)
    legacy = client.get(f"/api/v1/agent/runs/{run['id']}/stream")
    assert '私密推理' not in legacy.text


def test_historical_replay_reconstructs_thinking_state_at_cursor():
    import asyncio

    from app.agent.agui import sse

    payloads = [
        {'type': 'TEXT_MESSAGE_START', 'messageId': 'm', 'role': 'assistant'},
        *[{'type': 'TEXT_MESSAGE_CONTENT', 'messageId': 'm', 'delta': part}
          for part in ['<thi', 'nk>私密', '推理</think>答案']],
        {'type': 'TEXT_MESSAGE_END', 'messageId': 'm'},
        {'type': 'RUN_FINISHED', 'threadId': 't', 'runId': 'r'},
    ]

    class Repository:
        def get_run(self, _run_id):
            return {'id': 'r', 'conversation_id': 't', 'status': 'completed'}

        def list_events(self, _run_id, after=0, limit=1000, **_kwargs):
            return [{'event_id': i, 'type': 'agui', 'payload': payload}
                    for i, payload in enumerate(payloads, 1) if i > after][:limit]

    async def replay(after):
        return ''.join([event async for event in sse(Repository(), 'r', after)])

    complete = asyncio.run(replay(0))
    resumed = asyncio.run(replay(3))
    assert '私密' not in complete and '推理' not in complete
    assert '推理' not in resumed and '答案' in resumed


def test_filtered_reconnect_skips_prefix_but_keeps_late_terminal_patch(tmp_path):
    import asyncio

    from test_agent_persistence import workspace_at

    from app.agent.agui import sse
    from app.agent.repository import AgentRepository

    ws = workspace_at(tmp_path / "filtered")
    repo = AgentRepository(ws)
    run = repo.create_run("filtered", {"prompt": "恢复"}, {})
    repo.update_run(run["id"], public_identifiers_filtered=True)
    first = repo.append_event(run["id"], "agui", {"type": "RUN_STARTED", "threadId": run["conversation_id"],
                                                 "runId": run["id"]})
    repo.update_run(run["id"], status="completed")
    patch = {"type": "CUSTOM", "name": "late-repair", "value": {"state": "applied"}}
    last = repo.append_event(run["id"], "agui", patch)
    original = repo.list_events
    pages = []

    def tracked(run_id, after=0, limit=1000, **kwargs):
        pages.append((after, kwargs.get("event_types")))
        return original(run_id, after, limit, **kwargs)

    repo.list_events = tracked

    async def replay():
        return "".join([item async for item in sse(repo, run["id"], first["event_id"])])

    result = asyncio.run(replay())
    assert "RUN_STARTED" not in result and "late-repair" in result
    assert f"id: {last['event_id']}" in result
    assert all(after >= first["event_id"] for after, kinds in pages if kinds is None)
    ws.close()


def test_fragmented_identifiers_preserve_code_public_codes_and_urls():
    identifier = "01M7W82W02NDSGR5TJDHHZ6VY8"
    opaque = "5ce310f81e515736972e7f5a584d3717"
    url = f"https://example.com/results/{opaque}"
    original = (
        f"观测 R06，job_id={identifier}，版本 `{opaque[:8]}…`。"
        f"[来源]({url})，小区 320682RGT01F01P001。\n"
        f"```python\nvalue = '{identifier}'\n```\nUUID: {opaque}."
    )
    stream = PublicIdentifiers()
    result = "".join(stream.feed(character) for character in original) + stream.feed("", final=True)
    assert result == (
        f"观测 R06，job_id=…，版本 `…`。"
        f"[来源]({url})，小区 320682RGT01F01P001。\n"
        f"```python\nvalue = '{identifier}'\n```\nUUID: …."
    )


@pytest.mark.parametrize(("prompt", "visible"), [
    ("汇总当前观测的结果", False),
    ("请给我完整的结果集 ID", True),
    ("汇总结果，不要显示内部编号", False),
    ("给我观测和材料编号", False),
])
def test_public_stream_masks_identifiers_unless_requested(client, observation, prompt, visible):
    configure(client)
    identifier = observation["observation"]["id"]

    async def script(_messages, _info):
        yield "观测 R06，记录为 " + identifier[:8]
        yield identifier[8:]

    install_model(client, script)
    response = client.post("/api/v1/agent/runs", json={"request_id": "opaque-text", "prompt": prompt})
    assert response.status_code == 202, response.text
    run = wait_run(client, response.json()["id"])
    assert run["status"] == "completed"
    events, _ = agui_events(client, run["id"])
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "R06" in text
    assert (identifier in text) is visible
    if not visible:
        assert identifier[:8] not in text
    from app.agent.history import public_answer

    repository = client.app.state.agent_runtime.repository
    assert (identifier in public_answer(repository, repository.get_run(run["id"]))) is visible
