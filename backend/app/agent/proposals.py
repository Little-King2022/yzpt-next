"""Versioned plot proposals and manual handoff using the shared domain transaction."""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from ..core import UserError, now
from ..db import Entity, RunEvent, Workspace
from ..plots import Plots
from ..schemas import Geometry, PlotCollection, PlotSave
from .repository import AgentRepository, payload_hash


class PlotChange(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    plot_id: str
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="Partial merge of editable attributes. name is the plot display name; variety is cultivar. Omitted keys are preserved. Do not invent measured traits.",
    )
    geometry: Geometry | None = Field(
        default=None, description="Omit or null to preserve the saved boundary exactly."
    )

    @model_validator(mode="after")
    def editable(self):
        reserved = {
            "plot_code",
            "plot_seq",
            "field_id",
            "area_m2",
            "bbox",
            "centroid_lon",
            "centroid_lat",
            "region_code",
            "experiment_code",
            "field_code",
        }
        if reserved.intersection(self.properties):
            raise ValueError("小区标识与计算字段不能直接改写")
        if not self.properties and self.geometry is None:
            raise ValueError("提议缺少修改内容")
        return self


class ProposalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    base_revision: int = Field(ge=0)
    base_draft_revision: str
    changes: list[PlotChange] = Field(min_length=1, max_length=200)


class ProposalCreate(ProposalPatch):
    request_id: str = Field(min_length=1, max_length=200)
    run_id: str
    observation_id: str
    apply_if_current: bool = True


class ProposalAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=200)
    expected_version: int = Field(ge=1)


class ProposalView(BaseModel):
    id: str
    run_id: str
    observation_id: str
    title: str
    state: Literal["pending", "applied", "conflict", "rejected"]
    version: int
    base_revision: int
    base_draft_revision: str
    current_revision: int | None = None
    applied_revision: int | None = None
    conflicts: list[str] = Field(default_factory=list)
    changes: list[PlotChange]
    diff: list[dict[str, Any]]
    created_at: str
    updated_at: str
    source_proposal_id: str | None = None


class PlotContext(BaseModel):
    collection: PlotCollection
    draft_revision: str
    has_unsaved_draft: bool
    total_count: int = 0
    next_offset: int | None = None


class HandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=200)
    action: Literal["takeover", "release"]


class HandoffView(BaseModel):
    id: str
    run_id: str
    observation_id: str
    active: bool
    revision: int
    updated_at: str


def collection_hash(collection: dict) -> str:
    def canonical(value):
        # Browser JSON drops .0; numerically equal coordinates are the same draft.
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, (list, tuple)):
            return [canonical(item) for item in value]
        if isinstance(value, dict):
            return {key: canonical(item) for key, item in value.items()}
        return value

    return payload_hash(
        canonical(
            {
                "crs": collection["crs"],
                "revision": collection["revision"],
                "features": sorted(
                    collection["features"], key=lambda item: str(item.get("id", ""))
                ),
            }
        )
    )


class Proposals:
    def __init__(self, workspace: Workspace, plots: Plots):
        self.ws, self.plots = workspace, plots
        self.repository = AgentRepository(workspace)

    def context(self, observation_id: str) -> PlotContext:
        with self.ws.lock:
            saved = self.plots.collection(observation_id)
            drafts = [
                row["data"]["collection"]
                for row in self.ws.list("draft", observation_id)
                if "collection" in row["data"]
            ]
            draft = drafts[0] if drafts else saved
            return PlotContext(
                collection=saved,
                draft_revision=collection_hash(draft),
                has_unsaved_draft=collection_hash(draft) != collection_hash(saved),
                total_count=len(saved["features"]),
            )

    def _emit(self, session, event_type: str, data: dict) -> None:
        session.add(
            RunEvent(
                run_id=data.get("run_id"),
                data={
                    "schema_version": 1,
                    "at": now(),
                    "workspace_id": self.ws.binding()["workspace_id"],
                    "run_id": data.get("run_id"),
                    "type": event_type,
                    "payload": data,
                },
            )
        )

    def list(self) -> list[dict]:
        return [row["data"] for row in self.ws.list("agent_proposal")]

    def get(self, identifier: str) -> dict:
        return self.ws.get("agent_proposal", identifier)["data"]

    def handoffs(self) -> list[dict]:
        return [row["data"] for row in self.ws.list("agent_handoff")]

    def _conflicts(self, data: dict, context: PlotContext) -> list[str]:
        reasons = []
        if context.collection.revision != data["base_revision"]:
            reasons.append("saved_revision_changed")
        if context.draft_revision != data["base_draft_revision"]:
            reasons.append("draft_revision_changed")
        if context.has_unsaved_draft:
            reasons.append("unsaved_draft")
        if any(
            item["active"] and item["observation_id"] == data["observation_id"]
            for item in self.handoffs()
        ):
            reasons.append("manual_takeover")
        return reasons

    def create(self, body: ProposalCreate, *, rebase_of: str | None = None) -> dict:
        digest = payload_hash(body.model_dump(mode="json"))
        identifier = (
            "proposal-" + payload_hash({"run": body.run_id, "request": body.request_id})[:32]
        )
        with self.ws.lock:
            existing = next((item for item in self.list() if item["id"] == identifier), None)
            if existing:
                if existing["request_hash"] != digest:
                    raise UserError("提议请求编号已用于不同修改", "request_conflict", 409)
                if existing["state"] == "pending" and body.apply_if_current:
                    return self.apply(identifier)
                return existing
            run = self.repository.get_run(body.run_id)
            if run.get("observation_id") != body.observation_id:
                raise UserError("提议与任务绑定的观测不一致", "observation_mismatch", 409)
            context = self.context(body.observation_id)
            if context.collection.revision != body.base_revision:
                raise UserError("小区版本已改变，请重新读取并生成提议", "revision_conflict", 409)
            collection = context.collection.model_dump(mode="json")
            features = {item["id"]: item for item in collection["features"]}
            seen, diff = set(), []
            for change in body.changes:
                if change.plot_id not in features or change.plot_id in seen:
                    raise UserError("提议包含未知或重复小区", "invalid_proposal_plot", 409)
                seen.add(change.plot_id)
                before = features[change.plot_id]
                after = copy.deepcopy(before)
                after["properties"].update(change.properties)
                if change.geometry:
                    after["geometry"] = change.geometry.model_dump(mode="json")
                diff.append({"plot_id": change.plot_id, "before": before, "after": after})
            stamp = now()
            data = body.model_dump(mode="json") | {
                "id": identifier,
                "request_hash": digest,
                "state": "pending",
                "version": 1,
                "diff": diff,
                "conflicts": [],
                "created_at": stamp,
                "updated_at": stamp,
                "source_proposal_id": rebase_of,
            }
            with self.ws.session() as session:
                session.add(
                    Entity(
                        id=identifier,
                        kind="agent_proposal",
                        parent_id=body.observation_id,
                        name=body.title,
                        data=data,
                        created_at=stamp,
                        updated_at=stamp,
                    )
                )
                self._emit(session, "proposal.created", data)
            return self.apply(identifier) if body.apply_if_current else data

    def apply(self, identifier: str, expected_version: int | None = None, *, actor="agent") -> dict:
        with self.ws.lock:
            data = self.get(identifier)
            if data["state"] == "applied":
                return data
            if data["state"] == "rejected":
                raise UserError("提议已放弃", "proposal_closed", 409)
            if expected_version is not None and expected_version != data["version"]:
                raise UserError("提议状态已改变，请刷新", "proposal_version_conflict", 409)
            context = self.context(data["observation_id"])
            conflicts = self._conflicts(data, context)
            if conflicts:
                return self._update(
                    data,
                    state="conflict",
                    conflicts=conflicts,
                    current_revision=context.collection.revision,
                )
            collection = context.collection.model_dump(mode="json")
            patches = {item["plot_id"]: item["after"] for item in data["diff"]}
            collection["features"] = [
                patches.get(item["id"], item) for item in collection["features"]
            ]
            fields = self.ws.list("field", data["observation_id"])
            if not fields:
                raise UserError("观测没有田块", "field_missing", 409)

            def committed(session, revision):
                row = session.get(Entity, identifier)
                updated = data | {
                    "state": "applied",
                    "applied_revision": revision,
                    "conflicts": [],
                    "version": data["version"] + 1,
                    "updated_at": now(),
                }
                row.data, row.updated_at = updated, updated["updated_at"]
                # Clean drafts follow the applied saved version; dirty drafts never reach this transaction.
                for draft in session.scalars(
                    select(Entity).where(
                        Entity.kind == "draft", Entity.parent_id == data["observation_id"]
                    )
                ):
                    if "collection" in draft.data:
                        session.delete(draft)
                self._emit(session, "proposal.updated", updated)
                self._emit(
                    session,
                    "manual.operation" if actor == "human" else "domain.changed",
                    {
                        "run_id": data["run_id"],
                        "observation_id": data["observation_id"],
                        "actor": actor,
                        "operation": "proposal.apply",
                        "proposal_id": identifier,
                        "base_revision": data["base_revision"],
                        "revision": revision,
                    },
                )

            self.plots.save(
                PlotSave.model_validate(
                    collection
                    | {
                        "observation_id": data["observation_id"],
                        "field_id": fields[0]["id"],
                        "ignore_overlaps": all(
                            change.get("geometry") is None for change in data["changes"]
                        ),
                    }
                ),
                on_saved=committed,
                actor=actor,
                run_id=data["run_id"],
            )
            return self.get(identifier)

    def _update(self, data: dict, *, manual_operation: str | None = None, **changes) -> dict:
        updated = data | changes | {"version": data["version"] + 1, "updated_at": now()}
        with self.ws.session() as session:
            row = session.get(Entity, data["id"])
            row.data, row.updated_at = updated, updated["updated_at"]
            self._emit(session, "proposal.updated", updated)
            if manual_operation:
                self._emit(
                    session,
                    "manual.operation",
                    {
                        "run_id": data["run_id"],
                        "actor": "human",
                        "operation": manual_operation,
                        "proposal_id": data["id"],
                        "observation_id": data["observation_id"],
                    },
                )
        return updated

    def reject(self, identifier: str, version: int) -> dict:
        with self.ws.lock:
            data = self.get(identifier)
            if data["state"] == "rejected":
                return data
            if data["state"] == "applied" or data["version"] != version:
                raise UserError("提议状态已改变", "proposal_version_conflict", 409)
            return self._update(data, state="rejected", manual_operation="proposal.reject")

    def rebase(self, identifier: str, action: ProposalAction) -> dict:
        with self.ws.lock:
            data = self.get(identifier)
            replay_id = (
                "proposal-"
                + payload_hash({"run": data["run_id"], "request": "rebase-" + action.request_id})[
                    :32
                ]
            )
            previous = next((item for item in self.list() if item["id"] == replay_id), None)
            if previous:
                if previous.get("source_proposal_id") != identifier:
                    raise UserError("提议请求编号已用于其他修改", "request_conflict", 409)
                return previous
            if data["state"] == "applied" or data["version"] != action.expected_version:
                raise UserError("提议状态已改变", "proposal_version_conflict", 409)
            context = self.context(data["observation_id"])
            return self.create(
                ProposalCreate(
                    request_id="rebase-" + action.request_id,
                    run_id=data["run_id"],
                    observation_id=data["observation_id"],
                    title=data["title"],
                    base_revision=context.collection.revision,
                    base_draft_revision=context.draft_revision,
                    changes=data["changes"],
                    apply_if_current=False,
                ),
                rebase_of=identifier,
            )

    def handoff(self, run_id: str, body: HandoffRequest) -> dict:
        with self.ws.lock:
            run = self.repository.get_run(run_id)
            observation_id = run.get("observation_id")
            if not observation_id:
                raise UserError("任务未绑定观测", "observation_missing", 409)
            identifier = "handoff-" + run_id
            operation = (
                "handoff-control-" + payload_hash({"run": run_id, "request": body.request_id})[:32]
            )
            with self.ws.session() as session:
                prior = session.get(Entity, operation)
                if prior:
                    if prior.data["action"] != body.action:
                        raise UserError("接管请求编号冲突", "request_conflict", 409)
                    return prior.data["result"]
                stamp = now()
                result = {
                    "id": identifier,
                    "run_id": run_id,
                    "observation_id": observation_id,
                    "active": body.action == "takeover",
                    "revision": self.plots.revision(observation_id),
                    "updated_at": stamp,
                }
                row = session.get(Entity, identifier)
                if row:
                    row.data, row.updated_at = result, stamp
                else:
                    session.add(
                        Entity(
                            id=identifier,
                            kind="agent_handoff",
                            parent_id=observation_id,
                            data=result,
                            created_at=stamp,
                            updated_at=stamp,
                        )
                    )
                session.add(
                    Entity(
                        id=operation,
                        kind="handoff_control",
                        parent_id=run_id,
                        data={"action": body.action, "result": result},
                        created_at=stamp,
                        updated_at=stamp,
                    )
                )
                self._emit(
                    session,
                    "manual.operation",
                    result | {"actor": "human", "operation": body.action},
                )
                return result
