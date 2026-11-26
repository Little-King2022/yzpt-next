"""Native registry persistence and token compaction, with controlled model responses."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.exceptions import ModelHTTPError, RetryModelRequest, UsageLimitExceeded
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RunUsage, UsageLimits
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run
from test_plots import save_payload

from app.agent.compaction import ManagedCompaction
from app.agent.models import AgentModelConfig
from app.agent.script_tools import (
    ScriptToolDefinition,
    ScriptToolRegistration,
    ScriptToolRegistry,
    script_tools,
)
from app.capabilities.context import AgentDependencies

SOURCE = '''import sqlite3
def run(parameters, context):
    with sqlite3.connect(context['database_uri'], uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        count = db.execute('SELECT COUNT(*) FROM plot WHERE observation_id = ?',
                           (parameters.get('observation_id', context['observation_id']),)).fetchone()[0]
    return {'count': count, 'label': parameters.get('label', '')}
'''


def test_script_contract_matches_actual_domain_relationships(client, observation):
    ws = client.app.state.workspace
    deps = AgentDependencies(ws, 'test', observation['observation']['id'], lambda: None)
    contract = script_tools().tools['read_script_tool_contract'].function(SimpleNamespace(deps=deps))
    project = ws.list('project')[0]
    assert contract['relationships']['experiment.parent_id'] == 'project.id'
    assert ws.get('experiment', observation['experiment']['id'])['parent_id'] == project['id']
    assert contract['relationships']['field.parent_id'] == 'observation.id'
    assert ws.get('field', observation['field']['id'])['parent_id'] == deps.observation_id
    assert 'sensor' in contract['entity_kinds']
    assert ws.get('sensor', observation['sensor']['id'])


def test_runs_have_no_request_tool_or_token_budget(client):
    # Retired budget keys in stored profiles are accepted and ignored.
    configure(client, max_requests=2, max_tool_calls=3, max_tokens=1000)
    calls = 0
    async def stream(_messages, _info):
        nonlocal calls
        if calls < 51:
            calls += 1
            yield tool('get_current_datetime', {}, 'clock-' + str(calls))
        else:
            yield '无预算回归完成'
    client.app.state.agent_runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client)['id'], timeout=180)
    # Beyond the retired settings and the SDK's implicit 50-request default.
    assert run['status'] == 'completed' and run['usage']['tool_calls'] == 51
    assert run['usage']['requests'] == 52
    snapshot = client.app.state.agent_runtime.repository.get_run(run['id'])['model_snapshot']
    assert not {'max_requests', 'max_tokens'} & set(snapshot)


def test_script_register_restart_reuse_versions_and_tamper(client, observation):
    configure(client)
    run = start_without_model(client)
    ws = client.app.state.workspace
    obs = observation['observation']['id']
    client.post('/api/v1/plots:batch', json=save_payload(client, observation)).raise_for_status()
    deps = AgentDependencies(ws, run['id'], obs, lambda: None)
    definition = ScriptToolDefinition(name='count_plots', description='Count saved plot records',
                                      source=SOURCE, example_parameters={'label': '中文 空格'})
    result = asyncio.run(ScriptToolRegistry(ws).register(deps, definition, run_id=run['id']))
    assert result['registered'] and result['output'] == {'count': 6, 'label': '中文 空格'}
    assert result['artifact_ids'] and result['execution']['exit_code'] == 0
    # A new registry instance and run, with a changed parameter, cannot reuse a cached answer.
    new_run = start_without_model(client)
    registry = ScriptToolRegistry(ws)
    record = registry.get('count_plots')
    result = asyncio.run(registry.execute(deps, record, {'observation_id': 'absent'}, run_id=new_run['id']))
    assert result['validated'] and result['output']['count'] == 0
    definition.source += '\n# second version\n'
    second = asyncio.run(registry.register(deps, definition, run_id=new_run['id']))
    assert second['registered'] and second['version'] != record['version'] and len(registry.catalog()) == 2
    (ws.require() / record['source_path']).write_text('tampered', encoding='utf-8')
    with pytest.raises(ModelRetry, match='登记版本'):
        asyncio.run(registry.execute(deps, record, {}, run_id=new_run['id']))


def start_without_model(client):
    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _: FunctionModel(lambda _messages, _info: ModelResponse(parts=[TextPart('ok')]),
                                                    stream_function=short_stream)
    return wait_run(client, start(client)['id'])


async def short_stream(_messages, _info):
    yield 'ok'


@pytest.mark.parametrize(('source', 'reason'), [
    ("def run(parameters, context): raise ValueError('failed test')", 'execution_failed'),
    ("def run(parameters, context): print('bad stdout'); return 1", 'unexpected_stdout'),
    ("def run(parameters, context): return float('nan')", 'execution_failed'),
])
def test_failed_script_validation_is_not_published(client, source, reason):
    configure(client)
    run = start_without_model(client)
    ws = client.app.state.workspace
    deps = AgentDependencies(ws, run['id'], None, lambda: None)
    registry = ScriptToolRegistry(ws)
    result = asyncio.run(registry.register(deps, ScriptToolDefinition(
        name='invalid_tool', description='An invalid tool fixture', source=source,
    ), run_id=run['id']))
    assert not result['registered'] and not registry.catalog() and result['artifact_ids']
    assert result['diagnostic']['code'] == reason
    if 'failed test' in source:
        assert result['diagnostic']['line'] == 1 and 'ValueError: failed test' in result['message']
    deps.read_only = True
    with pytest.raises(ModelRetry, match='只读模式'):
        asyncio.run(registry.register(deps, ScriptToolDefinition(
            name='readonly_tool', description='Not permitted here', source=SOURCE,
        ), run_id=run['id']))


def test_large_source_and_large_json_publish_without_preview_truncation(client):
    configure(client)
    run = start_without_model(client)
    ws = client.app.state.workspace
    deps = AgentDependencies(ws, run['id'], None, lambda: None)
    registry = ScriptToolRegistry(ws)
    source = "# " + "x" * 65_000 + "\ndef run(parameters, context):\n    return {'list': ['测量结果'] * 12000}\n"
    result = asyncio.run(registry.register(deps, ScriptToolDefinition(
        name='large_result', description='Validate a large result', source=source,
    ), run_id=run['id']))
    assert result['registered'] and result['validated'] and result['output'] is None
    assert result['execution']['exit_code'] == 0 and not result['execution']['stdout']['bytes']
    assert registry.get('large_result')['version'] == result['version']

    artifact = result['output_artifact']
    assert artifact['size_bytes'] > 226_613 and artifact['kind'] == 'script_output'
    read = script_tools().tools['read_script_output'].function
    context = SimpleNamespace(deps=deps)
    offset, pages = 0, []
    while offset is not None:
        page = read(context, artifact['id'], offset=offset, limit=4095)
        pages.append(page['text'])
        offset = page['next_offset']
    assert json.loads(''.join(pages)) == {'list': ['测量结果'] * 12000}


def test_register_draft_reports_syntax_line_and_accepts_fixed_version(client):
    from app.agent.code_workspace import CodeDraftStore, CodeDraftUpdate
    from app.core import UserError

    configure(client)
    run = start_without_model(client)
    ws = client.app.state.workspace
    deps = AgentDependencies(ws, run['id'], None, lambda: None, conversation_id=run['conversation_id'])
    context = SimpleNamespace(deps=deps, run_id=run['id'])
    draft_store = CodeDraftStore(ws, run['conversation_id'])
    draft = draft_store.seed('summary.py', 'def run(parameters, context):\n    pass\n        return 2')
    tools = script_tools().tools
    register = tools['register_script_tool'].function
    registration = ScriptToolRegistration(
        name='summary_tool', description='Summarize example inputs',
        source_path=draft.path, source_sha256=draft.content_hash,
    )
    with pytest.raises(ModelRetry, match=r'summary\.py:3:\d+.*unexpected indent'):
        asyncio.run(register(context, registration))
    assert not ScriptToolRegistry(ws).catalog()
    fixed = draft_store.update(CodeDraftUpdate(
        path=draft.path, source='def run(parameters, context):\n    return 2\n',
        expected_hash=draft.content_hash,
    ))
    with pytest.raises(UserError, match='草稿已更新'):
        asyncio.run(register(context, registration))
    registration.source_sha256 = fixed.content_hash
    result = asyncio.run(register(context, registration))
    assert result['registered'] and result['output'] == 2
    seeded = tools['draft_script_tool'].function(context, registration.name, path='branch.py')
    assert seeded['path'] == 'branch.py' and seeded['content_hash'] == fixed.content_hash


def history():
    messages = [ModelRequest(parts=[UserPromptPart('Only read saved plots; preserve Job job-accepted.')])]
    for i in range(15):
        messages.extend([
            ModelResponse(parts=[ToolCallPart('read_example', {}, tool_call_id=str(i))]),
            ModelRequest(parts=[ToolReturnPart('read_example', 'payload ' * 2000, tool_call_id=str(i))]),
        ])
    messages.append(ModelRequest(parts=[UserPromptPart('Report the saved plot count.')]))
    return messages


def make_compactor(model):
    events, saved = [], []
    repo = SimpleNamespace(update_run=lambda *args, **kwargs: None,
                           append_event=lambda run, kind, data: events.append((kind, data)))
    config = AgentModelConfig(context_window=8192)
    capability = ManagedCompaction(config, repo, lambda run, messages: saved.append(list(messages)))
    ctx = RunContext(deps=SimpleNamespace(run_id='test'), model=model, usage=RunUsage(),
                     usage_limits=UsageLimits(request_limit=128), messages=history(), run_id='test')
    request = ModelRequestContext(model=model, messages=ctx.messages, model_settings=None,
                                  model_request_parameters=ModelRequestParameters())
    return capability, ctx, request, events, saved


def test_token_compaction_summarizes_and_accounts_usage_without_replaying_tools():
    summaries = []
    def summarize(messages, info):
        summaries.append(messages)
        return ModelResponse(parts=[TextPart('Read-only plot query. Job job-accepted is already accepted. Do not resubmit.')])
    cap, ctx, request, events, saved = make_compactor(FunctionModel(summarize))
    result = asyncio.run(cap.before_model_request(ctx, request))
    assert summaries and ctx.usage.requests == 1 and ctx.usage.total_tokens > 0
    assert len(result.messages) < len(history()) and saved
    assert any(kind == 'context.compacted' and data['changed'] for kind, data in events)
    # Every retained return still has its matching call; the recent user request survives.
    calls = {p.tool_call_id for m in result.messages for p in m.parts if isinstance(p, ToolCallPart)}
    assert all(p.tool_call_id in calls for m in result.messages for p in m.parts if isinstance(p, ToolReturnPart))
    assert any(isinstance(p, UserPromptPart) and p.content == 'Report the saved plot count.'
               for m in result.messages for p in m.parts)


def test_compaction_fallback_budget_checkpoint_and_context_error_retry():
    def unavailable(_messages, _info):
        raise ModelHTTPError(503, 'fixture', body='unavailable')
    cap, ctx, request, events, saved = make_compactor(FunctionModel(unavailable))
    result = asyncio.run(cap.before_model_request(ctx, request))
    assert len(result.messages) < len(history()) and saved
    ctx.usage.requests = 128
    with pytest.raises(UsageLimitExceeded):
        asyncio.run(cap.on_run_error(ctx, error=UsageLimitExceeded('limit')))
    assert ctx.usage.requests == 128 and events[-1][0] == 'context.checkpointed'
    cap, ctx, request, events, saved = make_compactor(FunctionModel(unavailable))
    error = ModelHTTPError(400, 'fixture', body={'code': 'context_length_exceeded'})
    with pytest.raises(RetryModelRequest):
        asyncio.run(cap.on_model_request_error(ctx, request_context=request, error=error))
    assert ctx.usage.requests == 0 and saved
    with pytest.raises(ModelHTTPError):
        asyncio.run(cap.on_model_request_error(ctx, request_context=request, error=error))
    # Authentication is not a compaction failure and must never be hidden by retries.
    cap.overflow_retried = False
    with pytest.raises(ModelHTTPError):
        asyncio.run(cap.on_model_request_error(ctx, request_context=request, error=ModelHTTPError(401, 'fixture')))


def test_streaming_context_overflow_retries_once_with_smaller_history():
    lengths = []
    async def stream(messages, _info):
        lengths.append(len(messages))
        if len(lengths) == 1:
            raise ModelHTTPError(400, 'fixture', body={'code': 'context_length_exceeded'})
        yield '恢复后完成'
    model = FunctionModel(stream_function=stream)
    cap, ctx, _, events, _ = make_compactor(model)
    cap.config = AgentModelConfig(context_window=2000000)
    agent = Agent(model, capabilities=[cap])
    async def run():
        async with agent.run_stream('继续只读任务', message_history=history(), deps=ctx.deps) as result:
            return await result.get_output(), result.usage
    output, usage = asyncio.run(run())
    assert output == '恢复后完成' and len(lengths) == 2 and lengths[1] < lengths[0]
    assert usage.requests >= 1
    assert any(kind == 'context.compacted' and data['reason'] == 'provider_context_limit' for kind, data in events)
