"""Library management mutates real registries and the active Harness inventory."""

import asyncio
import json
from pathlib import Path

from pydantic_ai.models.function import FunctionModel
from test_agent_harness import start
from test_agent_runtime import configure, wait_run
from test_plots import save_payload

from app.agent.background import live_bindings
from app.agent.script_tools import ScriptToolRegistry
from app.agent.skills import configured_skills
from app.capabilities.context import AgentDependencies
from app.services.project_context import project_facts


def catalog(client):
    response = client.get('/api/v1/agent/library')
    assert response.status_code == 200, response.text
    return response.json()['entries']


def detail(client, identifier):
    response = client.get('/api/v1/agent/library/entries/' + identifier)
    assert response.status_code == 200, response.text
    return response.json()


def change(client, entry, action):
    return client.post('/api/v1/agent/library/entries/' + entry['id'] + '/change', json={
        'action': action, 'expected_revision': entry['revision'],
    })


def test_script_crud_validates_named_files_and_keeps_old_evidence(client, observation):
    definition = {'name': 'query_experiment_name', 'display_name': '查询实验名称',
                  'description': 'Read the selected experiment', 'example_parameters': {},
                  'source': "def run(parameters, context):\n    return {'observation_id': context['observation_id']}\n"}
    response = client.post('/api/v1/agent/library/scripts', json={
        'definition': definition, 'observation_id': observation['observation']['id'],
    })
    assert response.status_code == 200, response.text
    first = response.json()
    assert Path(first['path']).name == 'query_experiment_name.py'
    assert first['title'] == '查询实验名称'
    root = client.app.state.workspace.require()
    old = root / first['path']
    assert old.is_file()
    # Metadata edits and source revisions have optimistic conflict checks.
    assert client.post('/api/v1/agent/library/scripts', json={'definition': definition}).status_code == 409
    definition['source'] += '# next version\n'
    updated = client.post('/api/v1/agent/library/scripts', json={
        'definition': definition, 'expected_revision': first['revision'],
    }).json()
    assert updated['version'] != first['version'] and old.is_file()
    assert change(client, first, 'disable').status_code == 409
    assert change(client, updated, 'disable').status_code == 200
    assert not ScriptToolRegistry(client.app.state.workspace).catalog()
    disabled = detail(client, first['id'])
    assert not disabled['enabled']
    definition['source'] += '# edited while disabled\n'
    disabled = client.post('/api/v1/agent/library/scripts', json={
        'definition': definition, 'expected_revision': disabled['revision'],
    }).json()
    assert not disabled['enabled'] and not ScriptToolRegistry(client.app.state.workspace).catalog()
    assert change(client, disabled, 'delete').status_code == 200
    assert old.is_file() and not any(x['kind'] == 'script' for x in catalog(client))
    assert client.app.state.workspace.list('artifact')


def test_skill_crud_and_mcp_settings_are_real_and_preserve_other_configuration(client):
    skill = {'name': 'plot-review', 'content': '---\nname: plot-review\ndescription: 核查小区\n---\n\n核对保存版本。'}
    result = client.post('/api/v1/agent/library/skills', json=skill)
    assert result.status_code == 200, result.text
    entry = result.json()
    runtime = client.app.state.agent_runtime
    _, manifest = asyncio.run(configured_skills(runtime.settings, runtime.ws.require()))
    assert 'plot-review' in manifest['loaded']
    assert change(client, entry, 'disable').status_code == 200
    _, disabled = asyncio.run(configured_skills(runtime.settings, runtime.ws.require(), disabled=['plot-review']))
    assert 'plot-review' not in disabled['loaded']
    entry = detail(client, entry['id'])
    assert change(client, entry, 'delete').status_code == 200
    assert list((runtime.ws.require() / '.agent-skills/.deleted').rglob('SKILL.md'))
    invalid = client.post('/api/v1/agent/library/skills', json=skill | {'content': 'wrong name and no header'})
    assert invalid.status_code == 422
    runtime.settings.write({'unrelated_setting': 'retain'})
    result = client.post('/api/v1/agent/library/mcp', json={
        'connection': {'id': 'metadata_service', 'url': 'http://127.0.0.1:65530/mcp', 'enabled': False},
    })
    assert result.status_code == 200, result.text
    entry = result.json()
    assert runtime.settings.read()['agent_mcp_connections'][0]['id'] == 'metadata_service'
    assert change(client, entry, 'enable').status_code == 200
    assert runtime.settings.read()['agent_mcp_connections'][0]['enabled']
    entry = detail(client, entry['id'])
    assert change(client, entry, 'delete').status_code == 200
    assert runtime.settings.read()['agent_mcp_connections'] == []
    assert runtime.settings.read()['unrelated_setting'] == 'retain'


def test_builtin_switch_affects_model_tools_and_basic_names_are_in_instructions(client, observation):
    configure(client)
    entry = detail(client, 'builtin:read_workspace_context')
    assert change(client, entry, 'disable').status_code == 200
    seen = []
    async def stream(messages, info):
        seen.append(info)
        assert 'read_workspace_context' not in {tool.name for tool in info.function_tools}
        assert '测试实验' in info.instructions
        assert 'experiment_id' in info.instructions and 'plot_code' in info.instructions
        yield '当前实验名称是测试实验。'
    client.app.state.agent_runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client, '当前实验名称是什么？', observation_id=observation['observation']['id'])['id'])
    assert run['status'] == 'completed', run
    assert run['usage']['tool_calls'] == 0 and run['usage']['requests'] == 1 and seen
    assert change(client, detail(client, 'builtin:load_capability'), 'disable').status_code == 409


def test_fresh_hierarchy_counts_reused_plot_codes_and_experiment_only_selection(client, observation):
    first = client.post('/api/v1/plots:batch', json=save_payload(client, observation))
    assert first.status_code == 200
    second = client.post('/api/v1/observations', json={
        'experiment_id': observation['experiment']['id'], 'code': 'R02', 'name': '拔节期',
        'observed_at': '2026-11-16T00:00:00Z', 'sensor_profile_id': observation['sensor']['id'],
    }).json()
    assert client.post('/api/v1/plots:apply', json={
        'source_observation_id': observation['observation']['id'], 'target_observation_id': second['id'],
    }).status_code == 200
    ws = client.app.state.workspace
    facts = project_facts(ws, second['id'])
    assert facts['project_plot_record_count'] == 12
    assert facts['project_distinct_plot_code_count'] == facts['experiment_distinct_plot_code_count'] == 6
    assert facts['experiment_observation_count'] == 2
    deps = AgentDependencies(ws, 'read-test', None, lambda: None, experiment_id=observation['experiment']['id'])
    assert json.loads(live_bindings(deps).split('\n', 1)[1])['project_facts']['current_experiment']['name'] == '测试实验'
    assert project_facts(ws, None)['current_experiment'] is None
    ws.update('experiment', observation['experiment']['id'], {'name': '新名称'})
    assert '新名称' in live_bindings(deps)


def test_old_hash_filename_migrates_without_breaking_original_file(client):
    import hashlib
    ws = client.app.state.workspace
    raw = b'def run(parameters, context): return 1\n'
    digest = hashlib.sha256(raw).hexdigest()
    path = ws.require() / f'.agent-tools/read_name/{digest}.py'
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    row = ws.add('agent_script_tool', {'name': 'read_name', 'version': digest,
        'source_path': path.relative_to(ws.require()).as_posix(), 'source_sha256': digest,
        'validated_at': '2026-11-16', 'description': 'Read a name', 'example_parameters': {}})
    root = ws.require()
    client.post('/api/v1/workspace/close').raise_for_status()
    client.post('/api/v1/workspace/open', json={'path': str(root)}).raise_for_status()
    current = ws.get('agent_script_tool', row['id'])['data']
    assert Path(current['source_path']).name == 'read_name.py'
    assert (root / current['source_path']).read_bytes() == raw and path.read_bytes() == raw
