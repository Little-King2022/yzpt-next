"""Ordinary image research; all computation uses the shared workshop Jobs."""

from __future__ import annotations

import io
import math
from pathlib import Path

from pydantic import Field
from pydantic_ai import BinaryContent, ModelRetry, RunContext, ToolReturn

from ..core import UserError, inside
from ..cv import image_study as studies
from ..cv import leaf_study
from .context import AgentDependencies


def add_read_tools(tools, *, vision: bool) -> None:
    @tools.tool
    def inspect_leaf_images(ctx: RunContext[AgentDependencies], request: leaf_study.LeafImageSource) -> dict:
        """Inspect ordinary leaf images and preserve all manual-measurement CSV columns.
        No invented time, CRS or plant identity. The unit is image; biological independence needs evidence."""
        ctx.deps.check_binding()
        try:
            if ctx.deps.access:
                ctx.deps.access.selected_source(request.source_dir)
            return leaf_study.inspect_images(request)
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def inspect_image_series(ctx: RunContext[AgentDependencies], request: studies.ImageSeriesSource) -> dict:
        """Inspect a user-granted ordinary image directory plus CSV/JSON metadata. No CRS or plots needed.
        Checks paths, subject-group identity and repeated-time design before submitting extraction."""
        ctx.deps.check_binding()
        try:
            if ctx.deps.access:
                ctx.deps.access.selected_source(request.source_dir)
            return studies.inspect_series(request)
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def list_image_studies(ctx: RunContext[AgentDependencies]) -> list[dict]:
        """List published leaf/image-series extractions and research analysis results."""
        ctx.deps.check_binding()
        return [v.model_dump(exclude={"files", "recipe", "summary"}) for v in studies.list_studies(ctx.deps.workspace)]

    @tools.tool
    def read_image_study(ctx: RunContext[AgentDependencies], study_id: str) -> dict:
        """Read exact results, QC, recipe, plots and statistics of a published study.
        Use the study ID in the completed Job result or list_image_studies, not the Job ID.
        Link the exact result with EntityLink('cv_image_study', study_id, readable_label) in render_ui."""
        ctx.deps.check_binding()
        try:
            return studies.read_study(ctx.deps.workspace, study_id).model_dump()
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def read_image_study_comparison(ctx: RunContext[AgentDependencies], study_id: str,
                                     group_a: str, group_b: str) -> dict:
        """Read one exact saved Tukey comparison by BOTH group labels before claiming significance.
        Never borrow a nearby row's p value. Nonsignificance does not establish equivalence."""
        ctx.deps.check_binding()
        try:
            view = studies.read_study(ctx.deps.workspace, study_id)
            if view.kind != "analysis" or group_a == group_b:
                raise UserError("请选择统计结果与两个不同组别", "image_series_comparison")
            pair = next((row for row in view.summary.get("tukey_kramer", [])
                         if {row["A"], row["B"]} == {group_a, group_b}), None)
            if pair is None:
                raise UserError("此统计结果没有该组别配对", "image_series_comparison")
            p_value = pair.get("p_tukey")
            if p_value is None or not math.isfinite(p_value) or not 0 <= p_value <= 1:
                raise UserError("该配对的显著性无法估计", "image_series_comparison_unavailable")
            return {"study_id": study_id, "trait": view.summary["trait"],
                    "time_bin": view.summary["time_bin"], "comparison": pair,
                    "alpha": 0.05, "significant": p_value < 0.05,
                    "unit": "每株跨时间均值", "equivalence_test": False}
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def read_image_study_file(ctx: RunContext[AgentDependencies], study_id: str, file: str,
                              offset: int = Field(default=0, ge=0),
                              limit: int = Field(default=6000, ge=100, le=30000)) -> str:
        """Read a registered CSV/JSON/text/Python result, including QC, source and reproduction evidence.
        Select an exact file returned by read_image_study. No directory grant is needed for this study's artifacts."""
        ctx.deps.check_binding()
        try:
            view = studies.read_study(ctx.deps.workspace, study_id)
            if file not in view.files or Path(file).suffix.lower() not in {".csv", ".json", ".txt", ".md", ".py"}:
                raise UserError("请选择此结果中的文本或表格文件", "image_series_text")
            path = inside(ctx.deps.workspace.require(), file)
            if path.stat().st_size > 20 * 1024**2:
                raise UserError("文本文件超过 20 MB", "image_series_text_size")
            text = path.read_text("utf-8-sig")
            header = f"File: {file} | offset: {offset}"
            if offset + limit < len(text):
                header += f" | next_offset: {offset + limit}"
            return header + "\n" + text[offset:offset + limit]
        except UserError as error:
            raise ModelRetry(error.title) from error

    @tools.tool
    def read_cv_reference(ctx: RunContext[AgentDependencies], source_dir: str, relative_file: str,
                          page: int = Field(default=1, ge=1), offset: int = Field(default=0, ge=0),
                          limit: int = Field(default=6000, ge=100, le=30000)) -> str:
        """Read a granted research reference (PDF page or text/JSON/CSV/code). Read-only, never executes code.
        PDF output includes the 1-based physical page; cite actual passages, not a presumed conclusion."""
        ctx.deps.check_binding()
        try:
            if ctx.deps.access:
                ctx.deps.access.selected_source(source_dir)
            path = inside(Path(source_dir), relative_file)
            if not path.is_file() or path.stat().st_size > 20 * 1024**2:
                raise UserError("参考文件不存在或超过 20 MB", "cv_reference_size")
            if path.suffix.lower() == ".pdf":
                from pypdf import PdfReader

                reader = PdfReader(path)
                if page > len(reader.pages):
                    raise UserError("PDF 页码超出范围", "cv_reference_page")
                text = reader.pages[page - 1].extract_text() or ""
                details = {"page": page, "pages": len(reader.pages)}
            elif path.suffix.lower() in {".txt", ".md", ".csv", ".json", ".py", ".ipynb"}:
                text = path.read_text("utf-8-sig")
                details = {}
            else:
                raise UserError("不支持此参考文件类型", "cv_reference_type")
            header = f"File: {relative_file} | offset: {offset}"
            if details:
                header += f" | PDF page: {details['page']}/{details['pages']}"
            if offset + limit < len(text):
                header += f" | next_offset: {offset + limit}"
            # Preserve real line breaks so Harness output handles can search and page lines.
            # A JSON object with one escaped text field becomes one enormous unsearchable line.
            return header + "\n" + text[offset:offset + limit]
        except UserError as error:
            raise ModelRetry(error.title) from error

    if vision:
        @tools.tool
        def view_image_study_plot(ctx: RunContext[AgentDependencies], study_id: str, file: str):
            """Load actual pixels of a saved plot or segmentation preview for visual interpretation.
            Segmentation overlay colors are artificial: never infer source-object color or material
            from the overlay. Paired previews show original on the left, overlay on the right.
            Choose an exact PNG path returned by read_image_study; never infer a plot from its filename."""
            from PIL import Image

            ctx.deps.check_binding()
            try:
                view = studies.read_study(ctx.deps.workspace, study_id)
                if file not in view.files or Path(file).suffix.lower() != ".png":
                    raise UserError("请选择此结果中的 PNG 图像", "image_series_preview")
                path = inside(ctx.deps.workspace.require(), file)
                with Image.open(path) as raw:
                    rgb = raw.convert("RGB")
                    rgb.thumbnail((1600, 1600))
                    output = io.BytesIO()
                    rgb.save(output, "PNG")
                return ToolReturn(return_value={"file": file, "status": "image_loaded",
                                                "preview_layout": view.summary.get("preview_layout"),
                                                "overlay_colors_are_artificial": "/previews/" in file},
                                  content=[file, BinaryContent(data=output.getvalue(), media_type="image/png")])
            except UserError as error:
                raise ModelRetry(error.title) from error


def add_write_tools(tools, submitted) -> None:
    @tools.tool
    async def extract_leaf_images(ctx: RunContext[AgentDependencies], request: leaf_study.LeafStudyRequest):
        """Run Leaf-only SAM on a granted CSV image collection, using a local SAM checkpoint in cv-train.
        Saves original-resolution PLA in pixel², union/XOR alternatives, masks, all metadata and QC.
        Defaults use RGB/union. Use reference_bgr/xor only for explicit historical-code reproduction;
        read that reference first. Submit then await_jobs, inspect actual mask previews before conclusions."""
        if ctx.deps.access:
            ctx.deps.access.selected_source(request.source_dir)
            ctx.deps.access.selected_source(str(Path(request.checkpoint).parent))
        return await submitted(ctx, lambda key: leaf_study.submit_extraction(
            ctx.deps.workspace, ctx.deps.jobs, request, operation_key=key,
            owner_run_id=ctx.run_id or ctx.deps.run_id))

    @tools.tool
    async def run_image_research_script(ctx: RunContext[AgentDependencies], study_id: str,
                                        request: leaf_study.ResearchScriptRequest):
        """Execute agent-authored Python analysis as a durable CPU Job; no prebuilt statistical method.
        Use a registered CSV input_file from read_image_study. script receives sys.argv[1]=immutable
        input CSV copy, sys.argv[2]=output directory. Available: pandas, numpy, scipy, matplotlib,
        statsmodels. Write CSVs/PNG plots and analysis.json (JSON object, finite numbers or null).
        For Classic statistical tables use {tables:[{title:'Chinese title',rows:[{column:value}]}],
        plus warnings:[str]. Save n/exclusions, units, methods and assumptions in that JSON.
        Put core results and sample counts first in display tables; use concise units and keep
        full precision, long explanations and extended diagnostics in metadata or CSV files.
        Do not mutate inputs, install packages, change application files/databases or read credentials.
        This is native Python with current-user permissions, not a sandbox. Source, input hash,
        stdout/stderr and execution are retained. Submit then await_jobs and inspect actual outputs."""
        return await submitted(ctx, lambda key: leaf_study.submit_script(
            ctx.deps.workspace, ctx.deps.jobs, study_id, request, operation_key=key,
            owner_run_id=ctx.run_id or ctx.deps.run_id))

    @tools.tool
    async def extract_image_series(ctx: RunContext[AgentDependencies], request: studies.ImageStudyRequest):
        """Extract seven rosette traits with a local Mask2Former checkpoint through a managed CV Job.
        Requires user-provided pixel scale and granted source/model directories. Does not train/register
        a production model. Saves all masks, QC previews, immutable input hashes and a reusable recipe."""
        if ctx.deps.access:
            ctx.deps.access.selected_source(request.source_dir)
            ctx.deps.access.selected_source(request.model_dir)
        return await submitted(ctx, lambda key: studies.submit_extraction(
            ctx.deps.workspace, ctx.deps.jobs, request, operation_key=key,
            owner_run_id=ctx.run_id or ctx.deps.run_id))

    @tools.tool
    async def analyze_image_series(ctx: RunContext[AgentDependencies], study_id: str,
                                   request: studies.ImageStudyAnalysis):
        """Submit growth curves, mixed-design repeated-measures ANOVA (GG correction), and Tukey-Kramer
        on per-subject time averages. Never treats images as independent biological replicates.
        Missing data fails unless complete_subjects is explicitly selected; exclusions are recorded."""
        return await submitted(ctx, lambda key: studies.submit_analysis(
            ctx.deps.workspace, ctx.deps.jobs, study_id, request, operation_key=key,
            owner_run_id=ctx.run_id or ctx.deps.run_id))

    @tools.tool
    async def reproduce_image_series(ctx: RunContext[AgentDependencies], study_id: str,
                                     request: studies.ImageSeriesSource):
        """Rebind a successful extraction's saved pipeline to another manifest/subset. Keeps the exact
        model hashes, preprocessing, thresholds, morphology and scale. A reused subset is a reproducibility
        check, not independent biological validation. The returned Job produces a new ordinary study."""
        if ctx.deps.access:
            ctx.deps.access.selected_source(request.source_dir)
        return await submitted(ctx, lambda key: studies.reproduce(
            ctx.deps.workspace, ctx.deps.jobs, study_id, request, operation_key=key,
            owner_run_id=ctx.run_id or ctx.deps.run_id))
