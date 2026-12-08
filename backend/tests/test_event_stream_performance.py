"""Exercise the public stream projection, paging and reconnect contract."""
import asyncio
import json

from sqlalchemy import event

from app.api import create_app
from app.core import Settings
from app.db import RunEvent


class StreamRequest:
    headers = {}

    async def is_disconnected(self):
        return False


def test_event_stream_drains_pages_without_n_plus_one_or_poll_delay(tmp_path, monkeypatch):
    api = create_app(settings=Settings(tmp_path / "settings"))
    ws = api.state.workspace
    ws.create(tmp_path / "中文 事件项目", {"name": "事件测试", "code": "EVENT"})
    initial_cursor = ws.event_cursor()
    expected = []
    with ws.session() as session:
        for index in range(1001):
            session.add(RunEvent(run_id="run", data={
                "type": "agui", "payload": {"type": "TEXT_MESSAGE_CONTENT", "delta": "文本"},
            }))
            record = {"type": "tool.finished", "run_id": "run", "conversation_id": "chat",
                      "workspace_id": "project", "at": "timestamp", "schema_version": 1,
                      "payload": {"toolCallId": str(index), "output": {"value": index}}}
            row = RunEvent(run_id="run", data=record)
            session.add(row)
            session.flush()
            expected.append((row.event_id, record))
    endpoint = next(route.endpoint for route in api.routes
                    if getattr(route, "path", None) == "/api/v1/events")
    queries = []

    @event.listens_for(ws.engine, "before_cursor_execute")
    def observe_query(_conn, _cursor, statement, *_):
        queries.append(statement)

    delays = []
    original_sleep = asyncio.sleep

    async def observe_sleep(delay):
        delays.append(delay)
        await original_sleep(0)

    monkeypatch.setattr("app.api.asyncio.sleep", observe_sleep)

    async def collect(after, number):
        response = await endpoint(StreamRequest(), last_event_id=str(after), workspace_epoch=None)
        received = []
        try:
            async for chunk in response.body_iterator:
                assert not chunk.startswith(":"), "Backlog must drain before the idle heartbeat"
                parts = chunk.splitlines()
                received.append((int(parts[0][4:]), json.loads(parts[2][6:])))
                if len(received) == number:
                    return received
        finally:
            await response.body_iterator.aclose()

    try:
        received = asyncio.run(collect(initial_cursor, len(expected)))
        for actual, (identifier, envelope) in zip(received, expected, strict=True):
            assert actual == (identifier, envelope["payload"] | {
                key: value for key, value in envelope.items() if key != "payload"
            })
        assert len(queries) == 2
        assert delays == [0]
        queries.clear()
        resumed = asyncio.run(collect(expected[-2][0], 1))
        assert resumed == received[-1:]
        assert len(queries) == 1
    finally:
        ws.close()
        api.state.telemetry.close()


def test_event_stream_keeps_classic_payload_and_rejects_old_epoch(tmp_path):
    api = create_app(settings=Settings(tmp_path / "settings"))
    ws = api.state.workspace
    ws.create(tmp_path / "中文 状态项目", {"name": "状态测试", "code": "STATE"})
    initial_cursor = ws.event_cursor()
    api.state.events.emit("job.updated", {"id": "job", "state": "running"})
    endpoint = next(route.endpoint for route in api.routes
                    if getattr(route, "path", None) == "/api/v1/events")

    async def read(epoch):
        response = await endpoint(StreamRequest(), last_event_id=str(initial_cursor), workspace_epoch=epoch)
        try:
            return await anext(response.body_iterator)
        finally:
            await response.body_iterator.aclose()

    try:
        chunk = asyncio.run(read(None))
        assert json.loads(chunk.splitlines()[2][6:]) == {"id": "job", "state": "running"}
        assert asyncio.run(read("previous-workspace")) == (
            'event: workspace.changed\ndata: {"resnapshot":true}\n\n'
        )
    finally:
        ws.close()
        api.state.telemetry.close()


def test_default_event_stream_uses_actual_home_epoch_when_project_is_closed(tmp_path):
    api = create_app(settings=Settings(tmp_path / "settings"))
    home = api.state.home_runtime.ws
    home.ensure()
    cursor = home.event_cursor()
    api.state.home_runtime.jobs.events.emit("job.updated", {"id": "home-job", "state": "running"})
    endpoint = next(route.endpoint for route in api.routes
                    if getattr(route, "path", None) == "/api/v1/events")

    async def read():
        response = await endpoint(StreamRequest(), last_event_id=str(cursor), workspace_epoch=home.epoch)
        try:
            first = await anext(response.body_iterator)
            api.state.workspace.create(tmp_path / "新打开 项目", {"name": "新项目", "code": "NEW"})
            async for chunk in response.body_iterator:
                if not chunk.startswith(":"):
                    assert chunk == 'event: workspace.changed\ndata: {"resnapshot":true}\n\n'
                    break
            return first
        finally:
            await response.body_iterator.aclose()

    try:
        chunk = asyncio.run(read())
        assert "event: job.updated\n" in chunk
        assert json.loads(chunk.splitlines()[2][6:]) == {"id": "home-job", "state": "running"}
    finally:
        api.state.workspace.close()
        home.close()
        api.state.telemetry.close()
