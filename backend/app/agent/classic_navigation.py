"""Typed Classic destinations shared by single and batch navigation tools."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ClassicPage = Literal["overview", "map", "attributes", "tasks", "catalog", "table", "phenotyping"]

NAVIGATION_GUIDE = """Classic navigation: use show_classic_results for saved Jobs, measurements,
result sets, analyses, or other exact saved results. Use show_classic_page for a general page and
show_classic_pages for several general pages. These tools build and validate the UI; do not also call render_ui
for the same navigation request. Pass real IDs from fresh bindings or the smallest relevant read.
For all available pages or a full menu, prefer show_classic_pages(pages=[...]) or no arguments:
the server resolves every real target and reports unavailable page types. Do not copy dozens of IDs
into links. Use links only for a small explicit selection or custom labels; never abbreviate IDs.
Pages: overview=experiment overview; map=observation imagery; attributes=observation digital plots;
table=an imported table dataset (not a raster); tasks=Jobs; catalog=data catalog;
phenotyping=phenotype workbench. A missing table dataset is not a missing map or plot-attributes page.
For a question about which page types you can open, list these seven types and their prerequisites
directly. Listing is not a request to generate buttons: do not render yet, inspect all observations,
audit imagery, or attach scientific/GUI-validation caveats. Say table needs a table dataset without
claiming the project has none. When actual targets/table availability are needed, list_classic_pages
with include_targets=true returns the bounded saved navigation inventory in one read; do not scan
each observation with read_observation just to build a menu. It does not render anything.
When asked for buttons for the pages just listed, preserve that scope. Use a batch instead of
hand-writing Tabs, children, component IDs or A2UI envelopes. No Skill load is needed for one button;
load classic-navigation for a broader navigation menu or recovering UI schema errors.
Navigation tools return status=rendered and rendered IDs when the buttons are already visible.
Then answer briefly and finish; do not generate test surfaces, recreate successful buttons, call a
second renderer, or claim the user has already navigated. If a tool fails, change the specific
invalid field using its recovery information; do not repeat identical arguments or delete surfaces
that were never created. User clicks perform local navigation without starting a new Agent run.
"""


class ClassicPageTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: ClassicPage = Field(description="overview: experiment; map/attributes: observation; table: table dataset")
    experiment_id: str | None = None
    observation_id: str | None = None
    dataset_id: str | None = None
    label: str = Field(default="在 Classic 中打开", min_length=1, max_length=96)


def select_classic_targets(ws, pages: list[ClassicPage], experiment_id: str | None = None) -> tuple[list[ClassicPageTarget], list[str]]:
    """Build exact destinations from saved records, without model transcription of long IDs."""
    from sqlalchemy import select

    from ..db import Entity

    if experiment_id:
        ws.get("experiment", experiment_id)
    experiments = [row for row in ws.list("experiment") if not experiment_id or row["id"] == experiment_id]
    observations = [row for row in ws.list("observation") if not experiment_id or row["parent_id"] == experiment_id]
    observations.sort(key=lambda row: (row["parent_id"], row["data"].get("observed_at", "")))
    observation_ids = {row["id"] for row in observations}
    targets, unavailable = [], []
    for page in dict.fromkeys(pages):
        count = len(targets)
        if page == "overview":
            targets.extend(ClassicPageTarget(page=page, experiment_id=row["id"], label=row["name"][:75] + " · 概览") for row in experiments)
        elif page in {"map", "attributes"}:
            suffix = "地图" if page == "map" else "小区属性"
            targets.extend(ClassicPageTarget(page=page, observation_id=row["id"], label=row["name"][:75] + " · " + suffix) for row in observations)
        elif page == "table":
            with ws.session() as session:
                query = select(Entity).where(Entity.kind == "dataset", Entity.deleted_at.is_(None),
                    Entity.data["kind"].as_string() == "table", Entity.parent_id.in_(observation_ids)).limit(65)
                targets.extend(ClassicPageTarget(page=page, dataset_id=row.id, label=row.name[:75] + " · 表格") for row in session.scalars(query))
        else:
            label = {"tasks": "作业", "catalog": "数据目录", "phenotyping": "表型工作台"}[page]
            targets.append(ClassicPageTarget(page=page, experiment_id=experiment_id, label=label))
        if len(targets) == count:
            unavailable.append(page)
    return targets, unavailable


def resolve_classic_target(ws, target: ClassicPageTarget) -> dict:
    """Resolve parents and validate the complete target before publishing any surface."""
    experiment_id, observation_id = target.experiment_id, target.observation_id
    dataset = ws.get("dataset", target.dataset_id) if target.dataset_id else None
    if dataset:
        if observation_id and dataset["parent_id"] != observation_id:
            raise ValueError("数据与观测不匹配")
        observation_id = dataset["parent_id"]
    observation = ws.get("observation", observation_id) if observation_id else None
    if observation:
        if experiment_id and observation["parent_id"] != experiment_id:
            raise ValueError("实验与观测不匹配")
        experiment_id = observation["parent_id"]
    if experiment_id:
        ws.get("experiment", experiment_id)
    if target.page in {"map", "attributes", "table"} and not observation_id:
        raise ValueError("此页面需要指定观测或数据")
    if target.page == "table" and (not dataset or dataset["data"].get("kind") != "table"):
        raise ValueError("表格页面需要指定表格数据；影像用 map，数字小区属性用 attributes")
    return {"component": "ClassicLink", "page": target.page,
            "workspaceId": ws.list("project")[0]["id"], "experimentId": experiment_id or "",
            "observationId": observation_id or "", "datasetId": target.dataset_id or "",
            "label": target.label}
