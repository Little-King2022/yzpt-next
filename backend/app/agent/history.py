"""Portable, versioned archives of the public conversation transcript."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlalchemy import select

from ..core import UserError, now, uid
from ..db import AgentRun, ControlRequest, Entity
from .agui import EVENT_TYPE, legacy_events
from .repository import AgentRepository, payload_hash, visible_runs
from .thinking_filter import PublicTextEvents

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_TURNS = 5000
MAX_CONVERSATIONS = 500


class HistoryTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(default="", max_length=32000)
    answer: str = Field(default="", max_length=MAX_ARCHIVE_BYTES)
    attachments: list[Annotated[str, Field(max_length=1024)]] = Field(default_factory=list, max_length=20)
    created_at: AwareDatetime
    continued: bool = False


class HistoryConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    turns: list[HistoryTurn] = Field(min_length=1, max_length=MAX_TURNS)


class HistoryImportResult(BaseModel):
    conversation_ids: list[str]


class ChatHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["yzpt-chat-history"]
    version: Literal[1]
    conversations: list[HistoryConversation] = Field(min_length=1, max_length=MAX_CONVERSATIONS)

    @model_validator(mode="after")
    def bound_total_turns(self) -> Self:
        if sum(len(item.turns) for item in self.conversations) > MAX_TURNS:
            raise ValueError("Too many turns in a single archive")
        return self


def public_answer(repository: AgentRepository, run: dict) -> str:
    from .public_identifiers import identifiers_requested

    cursor = 0
    events, chunks = [], []
    while page := repository.list_events(run["id"], cursor, limit=1000):
        cursor = page[-1]["event_id"]
        for event in page:
            if event["type"] == EVENT_TYPE:
                events.append(event["payload"])
            elif event["type"] == "ui.chunk":
                chunks.append(event["payload"])
    public = PublicTextEvents(hide_identifiers=(
        not run.get("public_identifiers_filtered") and not identifiers_requested(run.get("prompt", ""))
    ))
    messages: dict[str, list[str]] = {}
    for event in events or legacy_events(run, chunks):
        for item in public.process(event):
            if item["type"] == "TEXT_MESSAGE_START" and item.get("role") == "assistant":
                messages.setdefault(item["messageId"], [])
            elif item["type"] == "TEXT_MESSAGE_CONTENT" and item["messageId"] in messages:
                messages[item["messageId"]].append(item["delta"])
    return "\n\n".join(text for chunks in messages.values() if (text := "".join(chunks)).strip())


def export_history(repository: AgentRepository, session_id: str | None = None) -> ChatHistory:
    with repository.ws.session() as session:
        if session_id:
            repository._session_record_exists(session, session_id)
        sessions = [record for record in repository.list_sessions()
                    if not session_id or record["id"] == session_id]
        conversations = []
        turn_count = 0
        for record in sessions:
            turns = []
            for run in visible_runs(repository.root_runs(record["id"], session)):
                continued = run.get("answer_continuation", False)
                turns.append(HistoryTurn(
                    prompt="" if continued else run["prompt"], answer=public_answer(repository, run),
                    attachments=run.get("archived_attachments") or [
                        item["name"] for item in run.get("attachments", []) if item.get("name")
                    ], created_at=run.get("archived_at") or run["created_at"], continued=continued,
                ))
                controls = session.scalars(select(ControlRequest).where(
                    ControlRequest.run_id == run["id"],
                ))
                for control in sorted((row.data for row in controls if row.data["action"] == "input"),
                                      key=lambda item: item["received_at"]):
                    prompt = control.get("payload", {}).get("prompt")
                    if prompt:
                        turns.append(HistoryTurn(prompt=prompt, created_at=control["received_at"]))
            if turns:
                turn_count += len(turns)
                if turn_count > MAX_TURNS or len(conversations) >= MAX_CONVERSATIONS:
                    raise UserError("对话数量超过归档上限，请按会话导出", "history_too_large", 413)
                conversations.append(HistoryConversation(title=record["title"] or "会话", turns=turns))
        if not conversations:
            raise UserError("没有可导出的对话", "history_empty", 404)
        archive = ChatHistory(format="yzpt-chat-history", version=1, conversations=conversations)
        if len(archive.model_dump_json().encode()) > MAX_ARCHIVE_BYTES:
            raise UserError("历史归档超过 20 MB，请按会话导出", "history_too_large", 413)
        return archive


def import_history(repository: AgentRepository, archive: ChatHistory) -> list[str]:
    stamp = now()
    identifiers = []
    with repository.ws.session() as session:
        binding = repository.ws.binding()
        for conversation in archive.conversations:
            conversation_id = uid()
            identifiers.append(conversation_id)
            last_run = None
            for index, turn in enumerate(conversation.turns):
                identifier = uid()
                data = {
                    "id": identifier, "request_id": identifier, "conversation_id": conversation_id,
                    "root_run_id": identifier, "prompt": turn.prompt, "status": "completed",
                    "workspace_id": binding["workspace_id"], "workspace_epoch": repository.ws.epoch,
                    "created_at": stamp, "finished_at": stamp,
                    "archived_at": turn.created_at.isoformat(),
                    "model_snapshot": {}, "imported": True, "archive_index": index,
                    "archived_answer": turn.answer, "archived_attachments": turn.attachments,
                    "answer_continuation": turn.continued, "history_run_id": last_run,
                }
                if last_run is None:
                    created = data["archived_at"]
                    record = Entity(
                        id=conversation_id, kind="agent_session", name=conversation.title,
                        data={"id": conversation_id, "title": conversation.title, "title_source": "manual",
                              "created_at": created, "updated_at": stamp, "current_run_id": identifier},
                        created_at=created, updated_at=stamp,
                    )
                    session.add(record)
                else:
                    record.data = record.data | {"current_run_id": identifier}
                row = AgentRun(id=identifier, request_id=identifier, payload_hash=payload_hash(data), data=data)
                session.add(row)
                for event in _import_events(conversation_id, identifier, turn.answer):
                    repository._event(session, row, EVENT_TYPE, event)
                last_run = identifier
    return identifiers


def _import_events(conversation_id: str, run_id: str, answer: str):
    yield {"type": "RUN_STARTED", "threadId": conversation_id, "runId": run_id}
    if answer:
        yield {"type": "TEXT_MESSAGE_START", "messageId": run_id, "role": "assistant"}
        yield {"type": "TEXT_MESSAGE_CONTENT", "messageId": run_id, "delta": answer}
        yield {"type": "TEXT_MESSAGE_END", "messageId": run_id}
    yield {"type": "RUN_FINISHED", "threadId": conversation_id, "runId": run_id}


def imported_context(repository: AgentRepository, prior: dict) -> list:
    turns = []
    while prior.get("imported"):
        turns.append(prior)
        if not prior.get("history_run_id"):
            break
        prior = repository.get_run(prior["history_run_id"])
    messages = []
    for turn in reversed(turns):
        if turn["prompt"]:
            messages.append(ModelRequest(parts=[UserPromptPart(content=turn["prompt"])]))
        if turn["archived_answer"]:
            messages.append(ModelResponse(parts=[TextPart(content=turn["archived_answer"])]))
    return messages
