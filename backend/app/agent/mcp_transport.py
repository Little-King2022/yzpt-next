"""Initialize the mounted MCP service on demand without crossing lifespan task ownership."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any


class LazyMCPApp:
    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._application: Any = None
        self._running = False
        self._owner: asyncio.Task | None = None
        self._pending: asyncio.Future | None = None
        self._requests: asyncio.Queue = asyncio.Queue()
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(self):
        if self._owner is not None:
            raise RuntimeError("MCP lifespan is already running")
        self._requests = asyncio.Queue()
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()
        self._pending = None
        self._running = True
        owner = asyncio.create_task(self._serve(), name="mcp-lifespan")
        self._owner = owner
        try:
            yield
        finally:
            self._running = False
            self._stop.set()
            self._requests.put_nowait(None)
            # The SDK creates AnyIO task groups: their entry and exit must stay
            # in this same owner task, not in whichever request initialized it.
            try:
                await owner
            finally:
                self._owner = None

    async def _serve(self) -> None:
        while (pending := await self._requests.get()) is not None:
            published = False
            try:
                if not self._running:
                    raise RuntimeError("MCP service is shutting down")
                # Schema registration is CPU/import work, not request-loop work.
                application = await asyncio.to_thread(self._factory)
                async with application.router.lifespan_context(application):
                    if not self._running:
                        raise RuntimeError("MCP service is shutting down")
                    self._application = application
                    pending.set_result(application)
                    published = True
                    await self._stop.wait()
                return
            except BaseException as error:
                if not pending.done():
                    pending.set_exception(error)
                if published or not isinstance(error, Exception):
                    raise
                # A later request can retry a failed initialization. All callers
                # of this attempt observe its error; no partial app is published.
            finally:
                self._application = None

    async def ready(self):
        async with self._lock:
            if not self._running:
                raise RuntimeError("MCP lifespan is not running")
            if self._owner is None or self._owner.done():
                error = (None if self._owner is None or self._owner.cancelled()
                         else self._owner.exception())
                raise RuntimeError("MCP service stopped unexpectedly") from error
            if self._application is not None:
                return self._application
            if self._pending is None or self._pending.done():
                self._pending = asyncio.get_running_loop().create_future()
                # A disconnected request must not leave an unobserved init error.
                self._pending.add_done_callback(lambda future: future.exception())
                self._requests.put_nowait(self._pending)
            pending = self._pending
        # A cancelled/disconnected request does not cancel shared initialization.
        return await asyncio.shield(pending)

    async def __call__(self, scope, receive, send) -> None:
        application = await self.ready()
        await application(scope, receive, send)
