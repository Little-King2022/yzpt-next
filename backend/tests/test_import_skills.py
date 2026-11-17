"""Exercise real registration, Harness discovery and bounded import metadata."""
import asyncio
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from pydantic_ai import ModelRetry
from pydantic_ai.models.function import FunctionModel
from rasterio.transform import from_origin
from shapely.geometry import box
from test_agent_harness import start, tool
from test_agent_runtime import configure, wait_run

from app.agent.library_state import set_disabled
from app.agent.skill_tools import skill_tools
from app.agent.skills import configured_skills
from app.capabilities.context import AgentDependencies
from app.plots import Plots
from app.services.import_inspection import (
    audit_import_observation,
    inspect_import_source,
    list_import_directory,
)

CONTENT = '---\nname: import-review\ndescription: 核查真实导入数据\n---\n\n读取观测并核对 Job 与已保存的小区。\n'


def test_agent_registers_skill_during_run_and_next_catalog_loads_it(client, observation):
    configure(client)
    calls = [
        ('load_capability', {'id': 'skill_authoring'}),
        ('list_skill_library', {}),
        ('register_project_skill', {'name': 'import-review', 'content': CONTENT}),
        ('register_project_skill', {'name': 'import-review', 'content': CONTENT}),
        ('list_skill_library', {'identifier': 'skill:project:import-review'}),
    ]
    stage = 0

    async def stream(messages, info):
        nonlocal stage
        if stage < len(calls):
            name, args = calls[stage]
            stage += 1
            yield tool(name, args, 'skill-' + str(stage))
        else:
            yield '技能已登记，下个任务可用。'

    runtime = client.app.state.agent_runtime
    runtime.model_factory = lambda _: FunctionModel(stream_function=stream)
    run = wait_run(client, start(client, '把导入复核过程创建成技能')['id'], timeout=30)
    assert run['status'] == 'completed', run
    _, manifest = asyncio.run(configured_skills(runtime.settings, runtime.ws.require()))
    assert {'import-review', 'create-skills', 'data-import'} <= set(manifest['loaded'])
    entry = client.get('/api/v1/agent/library/entries/skill:project:import-review')
    assert entry.status_code == 200 and entry.json()['source'] == CONTENT
    # Use the physical registered result too; no task-file substitute or duplicate history.
    assert (runtime.ws.require() / '.agent-skills/import-review/SKILL.md').read_text(encoding='utf-8') == CONTENT
    assert not (runtime.ws.require() / '.agent-skills/.history').exists()


def test_skill_revision_history_disabled_and_read_only(client):
    runtime = client.app.state.agent_runtime
    deps = AgentDependencies(runtime.ws, 'test-skill', None, lambda: None)
    ctx = SimpleNamespace(deps=deps)
    functions = skill_tools(runtime.settings).tools
    register = functions['register_project_skill'].function
    first = register(ctx, 'import-review', CONTENT)
    updated_content = CONTENT + '\n发生冲突先核对已有作业。\n'
    with pytest.raises(ModelRetry, match='已更新'):
        register(ctx, 'import-review', updated_content)
    set_disabled(runtime.ws, 'disabled_skills', 'import-review', True)
    read = functions['list_skill_library'].function(ctx, identifier=first['id'])
    updated = register(ctx, 'import-review', updated_content, read['revision'])
    assert not updated['enabled']
    assert list((runtime.ws.require() / '.agent-skills/.history/import-review').glob('*.md'))
    with pytest.raises(ModelRetry):
        register(ctx, 'wrong-name', CONTENT)
    assert 'register_project_skill' not in skill_tools(runtime.settings, read_only=True).tools
    deps.read_only = True
    with pytest.raises(ModelRetry, match='只读'):
        register(ctx, 'new-skill', CONTENT)


def test_external_chinese_sources_metadata_and_pagination(tmp_path):
    folder = tmp_path / '中文 外部源'
    folder.mkdir()
    source = folder / 'RGB.tif'
    with rasterio.open(source, 'w', driver='GTiff', count=3, width=8, height=8,
                       dtype='uint8', crs='EPSG:32650', transform=from_origin(500000, 3300000, 1, 1)) as dst:
        dst.write(np.ones((3, 8, 8), dtype=np.uint8))
    original = source.read_bytes()
    for index in range(102):
        (folder / f'item-{index:03}.txt').write_text('source', encoding='utf-8')
    first = list_import_directory(str(folder))
    assert len(first['entries']) == 100 and first['next_offset'] == 100
    assert len(list_import_directory(str(folder), 100)['entries']) == 3
    meta = inspect_import_source(str(source))
    assert meta['count'] == 3 and meta['width'] == 8 and meta['crs'] == 'EPSG:32650'
    assert source.read_bytes() == original
    mask = folder / '小区.shp'
    gpd.GeoDataFrame({'source_id': [41]}, geometry=[box(500000, 3299995, 500005, 3300000)],
                     crs='EPSG:32650').to_file(mask)
    info = inspect_import_source(str(mask))
    assert info['feature_count'] == 1 and not info['missing_sidecars']
    mask.with_suffix('.prj').rename(mask.with_suffix('.prj.bak'))
    assert inspect_import_source(str(mask))['missing_sidecars'] == ['.prj']


def test_audit_detects_stacking_missing_files_without_claiming_gui(client, observation):
    ws = client.app.state.workspace
    obs = observation['observation']['id']
    for role, order in [('rgb', 0), ('dsm', 1)]:
        ws.add('dataset', {'kind': 'raster', 'path_rel': f'data/{role}.tif',
                          'thumbnail_rel': f'data/{role}.png', 'meta': {'data_role': role},
                          'style': {'order': order}}, obs)
    result = audit_import_observation(ws, Plots(ws), obs)
    assert result['plot_count'] == 0 and result['plot_revision'] == 0
    assert len(result['missing_dataset_ids']) == 2
    assert 'DSM 位于部分 RGB 图层上方' in result['warnings']
    assert 'gui_rendering_and_selection' in result['not_verified']
    assert ws.get('dataset', result['preview_dataset_id'])['data']['meta']['data_role'] == 'rgb'
