import pytest
from pydantic_ai import RunContext

from app.agent.office import OfficeDocument, OfficeSection, create_office
from app.capabilities.context import AgentDependencies
from app.capabilities.office import office_tools
from app.core import UserError


def test_provider_array_envelopes_and_table_contract():
    from pydantic import ValidationError

    section = OfficeSection.model_validate({
        'headers': {'item': ['小区', '覆盖度']},
        'paragraphs': {'item': '保留原值'},
        'rows': {'item': [{'item': ['P001', 0]}, {'item': ['P002', None]}]},
    })
    assert section.rows == [['P001', 0], ['P002', None]]
    assert section.paragraphs == ['保留原值']
    with pytest.raises(ValidationError):
        OfficeSection(rows=[['小区', '覆盖度']])
    with pytest.raises(ValidationError):
        OfficeSection(headers=['小区'], rows=[['P001', 0]])


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pdf'])
def test_office_roundtrip_content_and_missing_file(client, format):
    ws = client.app.state.workspace
    spec = OfficeDocument(name='中文 办公报告', format=format, title='小麦观测记录', sections=[
        OfficeSection(heading='观测数据', paragraphs=['保留真实零值和缺失值'],
                      headers=['小区', '覆盖度'], rows=[['P001', 0], ['P002', None]]),
    ])
    result = create_office(ws, 'office-test', spec)
    assert result['kind'] == 'office_document'
    assert result['visual_review'] == 'pending'
    artifact = client.get(f"/api/v1/agent/artifacts/{result['id']}").json()
    assert artifact['path_rel'].endswith('.' + format)
    content = client.get(f"/api/v1/agent/artifacts/{result['id']}/content")
    assert content.status_code == 200
    assert content.headers['cache-control'] == 'no-store'
    path = ws.require() / result['path_rel']
    if format == 'docx':
        from docx import Document
        doc = Document(path)
        assert doc.paragraphs[0].text == spec.title
        assert doc.tables[0].cell(1, 1).text == '0'
        from docx.oxml.ns import qn
        for style_name, font in [('Normal', '宋体'), ('Title', '微软雅黑'),
                                 ('Heading 1', '微软雅黑'), ('Heading 2', '微软雅黑'),
                                 ('List Paragraph', '宋体'), ('Light Shading Accent 1', '宋体')]:
            fonts = doc.styles[style_name].element.rPr.rFonts
            assert fonts.get(qn('w:eastAsia')) == font
            assert fonts.get(qn('w:eastAsiaTheme')) is None
            assert fonts.get(qn('w:asciiTheme')) is None
        defaults = doc.styles.element.find(qn('w:docDefaults'))
        assert defaults.find(qn('w:rPrDefault')).find(qn('w:rPr')).find(
            qn('w:rFonts')).get(qn('w:eastAsia')) == '宋体'
    elif format == 'xlsx':
        from openpyxl import load_workbook
        book = load_workbook(path)
        assert book.active['B4'].value == 0
        assert book.active['B5'].value is None
        book.close()
        assert result['formula_recalculation'] == 'not_performed'
    else:
        import pypdfium2
        pdf = pypdfium2.PdfDocument(path)
        page = pdf[0]
        bitmap = page.render(scale=1)
        assert bitmap.width > 500
        bitmap.close()
        page.close()
        pdf.close()
    local = client.get(f"/api/v1/agent/artifacts/{result['id']}/local-file").json()
    assert local['path'] == str(path.resolve())
    path.unlink()
    assert client.get(f"/api/v1/agent/artifacts/{result['id']}/content").status_code == 404


def test_office_publish_rejects_invalid_and_private_files(client):
    from app.agent.artifacts import register_file
    from app.agent.office import publish_office
    ws = client.app.state.workspace
    bad = ws.require() / 'bad.docx'
    bad.write_bytes(b'not a zip')
    with pytest.raises(UserError, match='无法读取'):
        publish_office(ws, 'office-test', bad)
    text = ws.require() / 'unsafe.exe'
    text.write_text('test')
    result = register_file(ws, 'office-test', text, 'task_file')
    assert client.get(f"/api/v1/agent/artifacts/{result['id']}/local-file").status_code == 415


def test_home_office_files_stay_in_home_scope_with_a_project_open(client):
    home = client.app.state.home_runtime.ws.ensure()
    spec = OfficeDocument(name='主页报告', format='pdf', title='主页报告',
                          sections=[OfficeSection(paragraphs=['独立于当前项目'])])
    result = create_office(home, 'home-office', spec)
    endpoint = f"/api/v1/agent/artifacts/{result['id']}/content"
    assert client.get(endpoint).status_code == 404
    assert client.get(endpoint, headers={'X-Agent-Scope': 'home'}).status_code == 200


def test_office_no_overwrite_and_readonly(client):
    ws = client.app.state.workspace
    spec = OfficeDocument(name='报告.docx', format='docx', title='报告',
                          sections=[OfficeSection(paragraphs=['正文'])])
    first = create_office(ws, 'office-test', spec)
    second = create_office(ws, 'office-test', spec)
    assert first['path_rel'] != second['path_rel']
    with pytest.raises(UserError):
        create_office(ws, 'office-test', spec.model_copy(update={'name': '../报告'}))
    deps = AgentDependencies(ws, 'office-test', None, lambda: None, read_only=True)
    from pydantic_ai.usage import RunUsage
    ctx = RunContext(deps=deps, model=None, usage=RunUsage())
    with pytest.raises(UserError, match='只读'):
        office_tools().tools['create_office_document'].function(ctx, spec)


def test_office_harness_skills_tools_and_persistent_artifacts(client):
    import json

    from pydantic_ai.models.function import DeltaToolCall
    from test_agent_runtime import configure, wait_run
    from test_agentic_workspace import install_model, tool_results

    configure(client)
    seen = {}

    async def script(messages, info):
        results = tool_results(messages)
        if not results:
            yield {0: DeltaToolCall(name='load_capability', json_args='{"id":"office_documents"}', tool_call_id='load-office')}
        elif results[-1].tool_name == 'load_capability':
            assert 'create_office_document' in [tool.name for tool in info.function_tools]
            yield {0: DeltaToolCall(name='create_office_document', json_args=json.dumps({'document': {
                'name': '中文会议记录', 'format': 'docx', 'title': '会议记录',
                'sections': [{'heading': '决定', 'paragraphs': ['检查真实文件']}]}}), tool_call_id='create-doc')}
        else:
            assert results[-1].content['kind'] == 'office_document'
            yield '文档已生成'

    install_model(client, script, seen=seen)
    response = client.post('/api/v1/agent/runs', json={'request_id': 'office-harness', 'prompt': '生成会议记录 Word'})
    run = wait_run(client, response.json()['id'], timeout=30)
    assert run['status'] == 'completed', run
    snapshot = client.get('/api/v1/agent/snapshot').json()
    artifacts = [a for a in snapshot['artifacts'] if a['run_id'] == run['id']]
    assert len(artifacts) == 1
    assert client.get(f"/api/v1/agent/artifacts/{artifacts[0]['id']}/content").status_code == 200
    assert 'office-word' in seen['instructions'][0]
    entries = client.get('/api/v1/agent/library').json()['entries']
    assert any(item['name'] == 'create_office_document' for item in entries)
