"""Cancellation between encrypted and public checkpoint publication remains recoverable."""

import asyncio
import json
from dataclasses import replace

import pytest
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    UserPromptPart,
)

from app.agent.persistence import ApplicationStepStore, public_history
from app.agent.protocol_context import context_path, load_protocol_context, save_protocol_context
from app.core import Settings, UserError

CONFIG = {"provider": "openai", "model_id": "fixture"}


def messages():
    return [ModelRequest(parts=[UserPromptPart("original")]),
            ModelResponse(parts=[ThinkingPart("private fixture"), TextPart("answer")]),
            ModelRequest(parts=[UserPromptPart("follow up")], instructions="before")]


def dumped(values):
    return json.loads(ModelMessagesTypeAdapter.dump_json(public_history(values)))


def test_cancellation_waits_for_public_commit_before_releasing_checkpoint_lock(tmp_path, monkeypatch):
    async def exercise():
        store = ApplicationStepStore(tmp_path, None, lambda: None)
        encrypted, release, public = asyncio.Event(), asyncio.Event(), []

        async def interleaved(snapshot):
            encrypted.set()
            await release.wait()
            public.append(snapshot)

        monkeypatch.setattr(store, "_save_application_snapshot", interleaved)
        task = asyncio.create_task(store.save_snapshot("checkpoint"))
        await encrypted.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and store._checkpoint_lock.locked()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert public == ["checkpoint"]
        assert not store._checkpoint_lock.locked()

    asyncio.run(exercise())


def test_private_previous_generation_recovers_exact_public_checkpoint(tmp_path):
    settings = Settings(tmp_path / "settings")
    old = messages()
    save_protocol_context(tmp_path, "run", old, public_history(old), CONFIG, settings=settings)
    new = [*old, ModelResponse(parts=[TextPart("new")])]
    save_protocol_context(tmp_path, "run", new, public_history(new), CONFIG, settings=settings)
    restored = load_protocol_context(tmp_path, "run", dumped(old), CONFIG, settings=settings, required=True)
    assert restored == old


def test_legacy_interrupted_pair_can_only_advance_authenticated_matching_history(tmp_path):
    settings = Settings(tmp_path / "settings")
    old = messages()
    newer = [*old[:-1], replace(old[-1], instructions="after"), ModelResponse(parts=[TextPart("recorded")])]
    save_protocol_context(tmp_path, "run", newer, public_history(newer), CONFIG, settings=settings)
    with pytest.raises(UserError):
        load_protocol_context(tmp_path, "run", dumped(old), CONFIG, settings=settings)
    restored = load_protocol_context(tmp_path, "run", dumped(old), CONFIG, settings=settings,
                                     allow_interrupted_advance=True)
    assert restored == newer
    assert b"private fixture" not in context_path(tmp_path, "run").read_bytes()
    corrupt = dumped(old)
    corrupt[-1]["parts"][0]["content"] = "different user intent"
    with pytest.raises(UserError):
        load_protocol_context(tmp_path, "run", corrupt, CONFIG, settings=settings, allow_interrupted_advance=True)
    with pytest.raises(UserError):
        load_protocol_context(tmp_path, "run", dumped(old), CONFIG | {"model_id": "different"},
                              settings=settings, allow_interrupted_advance=True)


def test_retry_after_empty_failed_run_keeps_prior_history_and_failed_user_task(client):
    from pydantic_ai.models.function import FunctionModel
    from test_agent_runtime import configure, wait_run

    configure(client)
    runtime = client.app.state.agent_runtime
    requests = []

    async def stream(history, info):
        if "Name this conversation" not in (info.instructions or ""):
            requests.append(history)
        yield "Recorded response"

    runtime.model_factory = lambda _config: FunctionModel(stream_function=stream)
    first = client.post("/api/v1/agent/runs", json={"request_id": "before-failure", "prompt": "Original objective"})
    first = wait_run(client, first.json()["id"])
    assert first["status"] == "completed"
    previous = runtime.repository.get_run(first["id"])
    failed = runtime.repository.create_run("empty-failure", {
        "conversation_id": first["conversation_id"], "prompt": "Additional source constraint",
    }, previous["model_snapshot"])
    runtime.repository.update_run(failed["id"], status="failed", error_code="protocol_context_unavailable")
    retry = client.post("/api/v1/agent/runs", json={
        "request_id": "after-failure", "conversation_id": first["conversation_id"], "prompt": "Continue now",
    })
    retry = wait_run(client, retry.json()["id"])
    assert retry["status"] == "completed", retry
    actual = ModelMessagesTypeAdapter.dump_json(requests[-1]).decode()
    assert all(text in actual for text in ("Original objective", "Recorded response",
                                           "Additional source constraint", "Continue now"))
    recovered = [e for e in runtime.repository.list_events(retry["id"])
                 if e["type"] == "protocol.history_recovered"]
    assert recovered[0]["payload"]["source_run_id"] == first["id"]
    assert recovered[0]["payload"]["empty_run_ids"] == [failed["id"]]
