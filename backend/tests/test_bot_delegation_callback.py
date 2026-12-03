"""A corrected child result must supersede older callbacks queued behind a Bot turn."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app.agent.bot_projects import BotDelegationView
from app.agent.bot_service import BotService


def test_callback_rechecks_latest_child_after_waiting_for_turn_lock():
    async def scenario():
        service = object.__new__(BotService)
        service._turn_lock = asyncio.Lock()
        service.bot_runtime = SimpleNamespace(config=SimpleNamespace(view=lambda: SimpleNamespace(configured=True)))
        current = SimpleNamespace(latest_run_id="old")
        service.delegations = SimpleNamespace(get_delegation=lambda _id: current)
        service._collect_child_run_evidence = lambda *_: ""
        service._execute_and_collect = AsyncMock(return_value=({"id": "bot-result"}, "Corrected result", []))
        service._record_notification = Mock()
        service.soul = SimpleNamespace(read_config=lambda: SimpleNamespace(wechat_push_enabled=True))
        service.gateway = SimpleNamespace(broadcast_proactive=AsyncMock())
        delegation = BotDelegationView(id="delegation", target_kind="modelops", project_name="工坊",
            workspace_id="workspace", conversation_id="conversation", initial_run_id="old", latest_run_id="old",
            goal="Read the saved statistics", status="completed", push_wechat=False, created_at="now", updated_at="now")
        await service._turn_lock.acquire()
        pending = asyncio.create_task(service._deliver_delegation_outcome(
            delegation, {"id": "old", "status": "completed"}, "Superseded interpretation"))
        await asyncio.sleep(0)
        assert not pending.done()
        current.latest_run_id = "corrected"
        service._turn_lock.release()
        await pending
        service._execute_and_collect.assert_not_called()
        service._record_notification.assert_not_called()
        await service._deliver_delegation_outcome(
            delegation, {"id": "corrected", "status": "completed"}, "Corrected interpretation")
        service._execute_and_collect.assert_awaited_once()
        prompt = service._execute_and_collect.call_args.kwargs["prompt"]
        assert "Corrected interpretation" in prompt
        assert "禁止发送微信" in prompt
        service._record_notification.assert_called_once()
        service.gateway.broadcast_proactive.assert_not_called()

    asyncio.run(scenario())
