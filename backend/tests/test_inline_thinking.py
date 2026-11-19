import json

from pydantic_ai.messages import ModelResponse, TextPart
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import agui_events, install_model, validate_agui

from app.agent.agui import AguiRecorder
from app.agent.persistence import public_history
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

        def list_events(self, _run_id, after=0, limit=1000):
            return [{'event_id': i, 'type': 'agui', 'payload': payload}
                    for i, payload in enumerate(payloads, 1) if i > after][:limit]

    async def replay(after):
        return ''.join([event async for event in sse(Repository(), 'r', after)])

    complete = asyncio.run(replay(0))
    resumed = asyncio.run(replay(3))
    assert '私密' not in complete and '推理' not in complete
    assert '推理' not in resumed and '答案' in resumed
