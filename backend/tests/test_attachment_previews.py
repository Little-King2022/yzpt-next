"""Regression coverage for document previews and large multimodal tool output."""
import base64
import io
import json
import os

import pytest
from pydantic_ai import BinaryContent
from pydantic_ai.messages import UserPromptPart
from pydantic_ai.models.function import DeltaToolCall
from test_agent_runtime import configure, wait_run
from test_agentic_workspace import install_model, tool_results


def upload(client, name, raw):
    response = client.post('/api/v1/agent/attachments:upload', json={
        'name': name, 'data_base64': base64.b64encode(raw).decode(),
    })
    assert response.status_code == 201, response.text
    return response.json()['id']


def test_large_image_reaches_model_as_binary_not_truncated_tool_text(client, observation):
    import numpy as np
    from PIL import Image

    stream = io.BytesIO()
    Image.fromarray(np.random.default_rng(2).integers(0, 256, (800, 1000, 3), dtype='uint8')).save(
        stream, format='PNG')
    assert len(stream.getvalue()) > 1000000
    identifier = upload(client, '中文 大图.png', stream.getvalue())
    configure(client)
    config = client.get('/api/v1/agent/config').json()['config']
    client.put('/api/v1/agent/config', json=config | {'supports_vision': True})
    received = []

    async def script(messages, _info):
        if not tool_results(messages):
            yield {0: DeltaToolCall(name='view_attachment_image',
                                    json_args=json.dumps({'attachment_id': identifier}),
                                    tool_call_id='large-image')}
        else:
            received.extend(content for message in messages for part in message.parts
                            if isinstance(part, UserPromptPart) and isinstance(part.content, list)
                            for content in part.content if isinstance(content, BinaryContent))
            assert tool_results(messages)[-1].content['status'] == 'image_loaded'
            yield '图片已收到'

    install_model(client, script)
    created = client.post('/api/v1/agent/runs', json={
        'request_id': 'large-image', 'prompt': '读取图片', 'attachment_ids': [identifier],
    })
    run = wait_run(client, created.json()['id'], timeout=30)
    assert run['status'] == 'completed', run
    assert len(received) == 1 and received[0].data.startswith(b'\x89PNG')
    events = client.get(f"/api/v1/agent/runs/{run['id']}/agui").text
    assert 'Tool output too large' not in events
    assert 'iVBORw0KGgo' not in events


def test_authenticated_content_for_third_party_viewers(client, observation, tmp_path):
    from docx import Document
    from openpyxl import Workbook
    from pypdf import PdfWriter

    from app.agent.attachment_readers import pdf_page, read_office_text

    def content(name, raw):
        identifier = upload(client, name, raw)
        response = client.get(f'/api/v1/agent/attachments/{identifier}/content')
        assert response.status_code == 200, response.text
        assert response.content == raw
        assert response.headers['cache-control'] == 'no-store'
        denied = client.get(f'/api/v1/agent/attachments/{identifier}/content',
                            headers={'Authorization': 'Bearer wrong'})
        assert denied.status_code == 401
        return identifier

    content('中文 文本.txt', '小麦\n田间记录'.encode('gb18030'))
    word = Document()
    word.add_paragraph('小麦表型记录')
    word.add_table(rows=1, cols=1).cell(0, 0).text = '小区 P001'
    stream = io.BytesIO()
    word.save(stream)
    content('试验 记录.docx', stream.getvalue())
    path = tmp_path / '读取 文档.docx'
    path.write_bytes(stream.getvalue())
    assert 'P001' in read_office_text(path)['text']
    workbook = Workbook()
    for i in range(105):
        workbook.active.append([i, 0, '<script>alert(1)</script>'])
    stream = io.BytesIO()
    workbook.save(stream)
    content('工作簿.xlsx', stream.getvalue())
    path = tmp_path / '读取 工作簿.xlsx'
    path.write_bytes(stream.getvalue())
    assert read_office_text(path, 100)['rows'][0][:2] == ['100', '0']
    pdf = PdfWriter()
    pdf.add_blank_page(width=300, height=400)
    stream = io.BytesIO()
    pdf.write(stream)
    content('扫描 文档.pdf', stream.getvalue())
    path = tmp_path / '扫描 文档.pdf'
    path.write_bytes(stream.getvalue())
    assert pdf_page(path, 1, 1024).startswith(b'\x89PNG')
    other = upload(client, '旧文档.doc', b'unknown')
    assert client.get(f'/api/v1/agent/attachments/{other}/content').status_code == 415
    large = tmp_path / '大文档.txt'
    with large.open('wb') as stream:
        stream.truncate(26 * 1024 * 1024)
    client.app.state.access.grant(str(large))
    response = client.post('/api/v1/agent/attachments', json={'paths': [str(large)]})
    assert response.status_code == 201
    identifier = response.json()[0]['id']
    assert client.get(f'/api/v1/agent/attachments/{identifier}/content').status_code == 413


@pytest.mark.skipif(not os.getenv('YZPT_LIVE_IMAGE_CONFIG'), reason='Requires existing live model config')
def test_existing_live_model_reads_image_through_harness(client, observation):
    from pathlib import Path

    from PIL import Image, ImageDraw, ImageFont

    from app.agent.config import ModelConfiguration
    from app.core import Settings

    live = ModelConfiguration(Settings(Path(os.environ['YZPT_LIVE_IMAGE_CONFIG'])))
    config = live.read()
    assert config.supports_vision
    client.put('/api/v1/agent/config', json=config.model_dump(mode='json'))
    client.app.state.agent_runtime.model_factory = live.model
    image = Image.new('RGB', (1000, 300), 'white')
    ImageDraw.Draw(image).text((40, 80), 'WHEAT PLOT 007', fill='black',
                              font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf', 80))
    stream = io.BytesIO()
    image.save(stream, format='PNG')
    identifier = upload(client, '识别 验证.png', stream.getvalue())
    created = client.post('/api/v1/agent/runs', json={
        'request_id': 'live-image', 'prompt': '调用 view_attachment_image 读取附件中的文字，原样回答。',
        'attachment_ids': [identifier],
    })
    run = wait_run(client, created.json()['id'], timeout=120)
    assert run['status'] == 'completed', run
    events = client.get(f"/api/v1/agent/runs/{run['id']}/agui").text
    assert 'view_attachment_image' in events
    answer = ''.join(json.loads(line[6:]).get('delta', '') for line in events.splitlines()
                     if line.startswith('data: ') and json.loads(line[6:]).get('type') == 'TEXT_MESSAGE_CONTENT')
    assert 'WHEAT PLOT 007' in answer.upper(), answer
