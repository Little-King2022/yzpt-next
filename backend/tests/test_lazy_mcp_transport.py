import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from anyio import create_task_group

from app.agent.mcp_transport import LazyMCPApp


def application(lifespan):
    return SimpleNamespace(router=SimpleNamespace(lifespan_context=lifespan))


def test_unused_mcp_does_not_construct_or_enter_service():
    calls = []
    service = LazyMCPApp(lambda: calls.append("unexpected"))

    async def scenario():
        async with service.lifespan():
            await asyncio.sleep(0)
            assert not calls
        assert not calls
        with pytest.raises(RuntimeError, match="not running"):
            await service.ready()

    asyncio.run(scenario())


def test_concurrent_first_requests_share_owner_and_request_cancel_does_not_stop_it():
    calls, lifecycle = [], []

    async def scenario():
        entering, release = asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def lifespan(_app):
            lifecycle.append(("enter", asyncio.current_task()))
            entering.set()
            await release.wait()
            try:
                yield
            finally:
                lifecycle.append(("exit", asyncio.current_task()))

        app = application(lifespan)

        def factory():
            calls.append("create")
            return app

        service = LazyMCPApp(factory)
        async with service.lifespan():
            first = asyncio.create_task(service.ready())
            others = [asyncio.create_task(service.ready()) for _ in range(5)]
            await entering.wait()
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            release.set()
            assert all(item is app for item in await asyncio.gather(*others))
            assert calls == ["create"]
            assert await service.ready() is app
        assert [step for step, _ in lifecycle] == ["enter", "exit"]
        assert lifecycle[0][1] is lifecycle[1][1]
        assert lifecycle[0][1] is not asyncio.current_task()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["factory", "lifespan"])
def test_failed_initialization_can_retry_without_publishing_partial_app(failure):
    calls, closed = [], []

    async def scenario():
        @asynccontextmanager
        async def lifespan(_app):
            if len(calls) == 1 and failure == "lifespan":
                raise ValueError("initialization failed")
            try:
                yield
            finally:
                closed.append(True)

        app = application(lifespan)

        def factory():
            calls.append("create")
            if len(calls) == 1 and failure == "factory":
                raise ValueError("initialization failed")
            return app

        service = LazyMCPApp(factory)
        async with service.lifespan():
            outcomes = await asyncio.gather(service.ready(), service.ready(), return_exceptions=True)
            assert len(calls) == 1
            assert all(isinstance(error, ValueError) for error in outcomes)
            assert service._application is None
            assert await service.ready() is app
            assert len(calls) == 2
        assert closed == [True]

    asyncio.run(scenario())


def test_shutdown_during_initialization_closes_in_owner_and_rejects_pending_request():
    lifecycle = []

    async def scenario():
        entering, release = asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def lifespan(_app):
            lifecycle.append(("enter", asyncio.current_task()))
            entering.set()
            await release.wait()
            try:
                yield
            finally:
                lifecycle.append(("exit", asyncio.current_task()))

        service = LazyMCPApp(lambda: application(lifespan))
        context = service.lifespan()
        await context.__aenter__()
        request = asyncio.create_task(service.ready())
        await entering.wait()
        closing = asyncio.create_task(context.__aexit__(None, None, None))
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(RuntimeError, match="shutting down"):
            await request
        await asyncio.wait_for(closing, timeout=2)
        assert lifecycle[0][1] is lifecycle[1][1]
        assert service._application is None

    asyncio.run(scenario())


def test_unauthenticated_mounted_mcp_does_not_initialize(client, monkeypatch):
    calls = []

    def unexpected(*_args):
        calls.append(True)
        raise AssertionError("Unauthenticated requests cannot initialize MCP")

    monkeypatch.setattr("app.agent.mcp.create_mcp_server", unexpected)
    response = client.post("/api/v1/mcp/", headers={"Authorization": "Bearer wrong"}, json={})
    assert response.status_code == 401
    assert not calls


def test_unexpected_sdk_lifespan_failure_does_not_deadlock_later_requests():
    async def scenario():
        fail = asyncio.Event()

        async def background():
            await fail.wait()
            raise ValueError("SDK background failure")

        @asynccontextmanager
        async def lifespan(_app):
            async with create_task_group() as tasks:
                tasks.start_soon(background)
                yield

        service = LazyMCPApp(lambda: application(lifespan))
        with pytest.raises(ExceptionGroup, match="TaskGroup"):
            async with service.lifespan():
                await service.ready()
                owner = service._owner
                fail.set()
                assert owner is not None
                await asyncio.wait({owner}, timeout=2)
                assert owner.done()
                with pytest.raises(RuntimeError, match="stopped unexpectedly"):
                    await asyncio.wait_for(service.ready(), timeout=2)

    asyncio.run(scenario())
