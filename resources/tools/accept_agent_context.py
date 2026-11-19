"""Real model authoring/reuse and compaction on an isolated copy of saved project metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import secrets
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from accept_agent_model import (  # noqa: E402
    MetadataSettings,
    copy_metadata,
    file_hash,
    request_json,
    stream_chunks,
)

from app.agent.config import ModelConfiguration  # noqa: E402
from app.agent.script_tools import ScriptToolRegistry  # noqa: E402
from app.core import Settings  # noqa: E402


def domain_hash(database: Path) -> str:
    """Ignore desktop view/audit state, while retaining exact saved business rows."""
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as db:
        entities = list(db.execute("SELECT * FROM entity WHERE kind IN ('project','experiment','observation','field','dataset','sensor') ORDER BY id"))
        plots = list(db.execute('SELECT * FROM plot ORDER BY id'))
    return hashlib.sha256(json.dumps([entities, plots], ensure_ascii=False).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config-directory', required=True, type=Path)
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--observation-id', required=True)
    args = parser.parse_args()
    source = args.workspace.resolve()
    output = ROOT / 'artifacts/agent-context' / (time.strftime('%Y%m%dT%H%M%S') + '-' + secrets.token_hex(3))
    output.mkdir(parents=True)
    target = output / '中文 工具与压缩验收'
    report = {'status': 'started', 'runs': []}
    logging.disable(logging.CRITICAL)
    from loguru import logger
    logger.remove()
    try:
        report['source_before'] = copy_metadata(source, target)
        report['domain_before'] = domain_hash(target / 'yzpt.db')
        original = Settings(args.config_directory)
        config = ModelConfiguration(original).read()
        settings = MetadataSettings(original, target, config.max_requests, config.max_runtime_seconds)
        settings.write({'agent_read_only': False})
        ModelConfiguration(settings).install_snapshot(config)
        from fastapi.testclient import TestClient
        from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

        from app.api import create_app

        token = secrets.token_urlsafe(32)
        app = create_app(token, secrets.token_urlsafe(32), settings)
        with TestClient(app, headers={'Authorization': 'Bearer ' + token}) as client:
            runtime = app.state.agent_runtime
            with sqlite3.connect((target / 'yzpt.db').as_uri() + '?mode=ro', uri=True) as db:
                expected = dict(db.execute('SELECT observation_id, COUNT(*) FROM plot GROUP BY observation_id'))
            report['expected_counts'] = expected

            def run_case(prompt, *, conversation=None):
                started = time.monotonic()
                run = request_json(client, 'POST', '/agent/runs', {
                    'request_id': secrets.token_hex(16), 'prompt': prompt,
                    'observation_id': args.observation_id, 'conversation_id': conversation,
                })
                while True:
                    run = request_json(client, 'GET', '/agent/runs/' + run['id'])
                    if run['status'] not in {'queued', 'running', 'waiting_job'}:
                        break
                    if time.monotonic() - started > 240:
                        request_json(client, 'POST', '/agent/runs/' + run['id'] + ':cancel', {'request_id': secrets.token_hex(16)})
                        raise RuntimeError('acceptance_deadline')
                    time.sleep(.2)
                stream = client.get('/api/v1/agent/runs/' + run['id'] + '/stream').text
                (output / (run['id'] + '.sse')).write_text(stream, encoding='utf-8')
                chunks = stream_chunks(stream)
                calls = [x['toolName'] for x in chunks if x.get('type') == 'tool-input-available']
                answer = ''.join(x.get('delta', '') for x in chunks if x.get('type') == 'text-delta')
                events = runtime.repository.list_events(run['id'], limit=10000)
                report['runs'].append({
                    'id': run['id'], 'prompt': prompt, 'status': run['status'], 'usage': run['usage'],
                    'seconds': time.monotonic() - started, 'tools': calls, 'answer': answer,
                    'context_events': [x for x in events if x['type'].startswith('context.')],
                })
                (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
                print(json.dumps({'stage': len(report['runs']), 'status': run['status'], 'tools': calls}), flush=True)
                assert run['status'] == 'completed', 'run_not_completed'
                return run, calls, chunks

            _, calls, chunks = run_case('按观测 ID 统计整个项目已保存数字小区的数量。请补齐缺少的可复用 Python 查询工具并登记到项目工具目录，供以后对话复用；支持 observation_id 参数，为空时统计全部观测，返回 counts 映射。只读查询。')
            assert 'register_script_tool' in calls, 'no_authored_tool'
            registry = ScriptToolRegistry(app.state.workspace)
            catalog = registry.catalog()
            assert catalog, 'no_validated_tool'
            registrations = [x.get('output', {}) for x in chunks if x.get('type') == 'tool-output-available']
            validated = [x for x in registrations if isinstance(x, dict) and x.get('registered') is True]
            assert validated, 'no_registration_evidence'
            assert all(int(validated[-1]['output']['counts'].get(key, -1)) == value for key, value in expected.items()), 'authored_count_mismatch'
            # New conversation, no inherited message history. Discovery comes from persisted registry.
            _, calls, chunks = run_case('在这个新会话中复用项目里刚登记的统计工具，只查询当前观测的小区数量，不重新编写工具。')
            assert 'run_script_tool' in calls and 'register_script_tool' not in calls, 'reuse_missing'
            executions = [x.get('output', {}) for x in chunks if x.get('type') == 'tool-output-available']
            reused = [x for x in executions if isinstance(x, dict) and x.get('validated') is True]
            assert reused and int(reused[-1]['output']['counts'][args.observation_id]) == expected[args.observation_id], 'reuse_count_mismatch'
            report['catalog'] = catalog

            # Explicit synthetic conversation pressure only; no invented domain data or tool results.
            ModelConfiguration(settings).install_snapshot(config.model_copy(update={
                'context_window': 32768, 'compaction_threshold': .5,
            }))
            binding = runtime._binding()
            seed = runtime.repository.create_run(secrets.token_hex(16), {
                'prompt': '上下文压缩压力验收；只读取真实数字小区，不修改业务数据。',
                'workspace_id': binding[1], 'workspace_epoch': binding[2],
                'observation_id': args.observation_id, 'context': {},
            }, config.model_dump(mode='json'))
            history = [ModelRequest(parts=[UserPromptPart('只读检查真实小区数量；以下重复文本仅用于上下文压力测试，不是项目数据。')])]
            for i in range(18):
                history.extend([
                    ModelRequest(parts=[UserPromptPart(f'压力样本 {i}：' + 'This is redundant context pressure text, not business data. ' * 200)]),
                    ModelResponse(parts=[TextPart('已收到压力样本。')]),
                ])
            runtime._persist_history(seed['id'], history)
            runtime.repository.update_run(seed['id'], status='completed')
            _, _, _ = run_case('当前一共有多少个数字小区？', conversation=seed['conversation_id'])
            last = report['runs'][-1]
            assert any(x['type'] == 'context.compacted' and x['payload']['changed'] for x in last['context_events']), 'no_compaction'
            assert str(expected[args.observation_id]) in last['answer'], 'post_compaction_count_mismatch'
            report['status'] = 'passed'
    except Exception as error:
        report.update(status='failed', failure_type=type(error).__name__, failure_code=getattr(error, 'code', None))
        if isinstance(error, (AssertionError, RuntimeError)):
            report['failure_code'] = str(error)
    finally:
        report['source_unchanged'] = file_hash(source / 'yzpt.db') == report.get('source_before')
        report['source_domain_unchanged'] = domain_hash(source / 'yzpt.db') == report.get('domain_before')
        report['copy_domain_unchanged'] = domain_hash(target / 'yzpt.db') == report.get('domain_before')
        if not report['source_domain_unchanged'] or not report['copy_domain_unchanged']:
            report['status'] = 'failed'
        (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'status': report['status'], 'report': str(output / 'report.json')}))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
