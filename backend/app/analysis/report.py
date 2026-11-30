from __future__ import annotations

import re
from pathlib import Path

from .schemas import AnalysisView


def _number(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.5g}"
    return str(value)


def _wrap_reference(value: str, width: int = 32) -> str:
    return re.sub(r"[^\s/\\]{33,}", lambda match: "\u200b".join(
        match.group()[index:index + width] for index in range(0, len(match.group()), width)
    ), value)


def create_report(path: Path, title: str, project: str, analyses: list[AnalysisView],
                  selections: list[dict] | None = None, *, selection_chart: Path | None = None) -> None:
    """Create an evidence-led report; prose never invents scientific conclusions."""
    from docx import Document
    from docx.enum.table import WD_ALIGN_VERTICAL
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    from ..core import now

    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.75)
    section.left_margin = section.right_margin = Inches(0.8)
    for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3"):
        style = document.styles[name]
        style.font.name = "Microsoft YaHei"
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.font.underline = False
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        for border in style.element.get_or_add_pPr().findall(qn("w:pBdr")):
            border.getparent().remove(border)
    normal = document.styles["Normal"]
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.line_spacing = 1.2
    for name in ("Heading 1", "Heading 2"):
        document.styles[name].paragraph_format.space_before = Pt(14)
        document.styles[name].paragraph_format.space_after = Pt(7)
    document.styles["Title"].font.size = Pt(26)
    document.styles["Heading 1"].font.size = Pt(17)
    document.styles["Heading 2"].font.size = Pt(12)
    header = section.header.paragraphs[0]
    header.text = project
    header.style = document.styles["Normal"]
    for run in header.runs:
        run.font.size = Pt(9)
    footer = section.footer.paragraphs[0]
    footer.add_run("作物表型参数解析平台  ·  ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)

    def paragraph(text: str):
        return document.add_paragraph(text)

    def reference(text: str):
        p = paragraph(_wrap_reference(text))
        p.paragraph_format.line_spacing = 1.1
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.space_before = Pt(0)
        for run in p.runs:
            run.font.size = Pt(9)
        return p

    def table(headers: list[str], rows: list[list], limit: int = 60):
        grid = document.add_table(rows=1, cols=len(headers))
        grid.autofit = False
        widths = [6.9 / len(headers)] * len(headers)
        if len(headers) > 1 and "小区编码" in headers[0]:
            widths = [2.8, *[(6.9 - 2.8) / (len(headers) - 1)] * (len(headers) - 1)]
        for column, width in zip(grid.columns, widths, strict=True):
            column.width = Inches(width)
        properties = grid._tbl.tblPr
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            border = OxmlElement("w:" + edge)
            for key, value in (("val", "single"), ("sz", "4"), ("color", "D9D9D9")):
                border.set(qn("w:" + key), value)
            borders.append(border)
        properties.append(borders)
        repeat = OxmlElement("w:tblHeader")
        grid.rows[0]._tr.get_or_add_trPr().append(repeat)
        for cell, label in zip(grid.rows[0].cells, headers, strict=True):
            cell.text = label
        for values in rows[:limit]:
            for cell, value in zip(grid.add_row().cells, values, strict=True):
                cell.text = _number(value)
        for row_index, row in enumerate(grid.rows):
            cant_split = OxmlElement("w:cantSplit")
            row._tr.get_or_add_trPr().append(cant_split)
            for cell, width in zip(row.cells, widths, strict=True):
                cell.width = Inches(width)
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                tc_properties = cell._tc.get_or_add_tcPr()
                margins = OxmlElement("w:tcMar")
                for edge in ("top", "left", "bottom", "right"):
                    element = OxmlElement("w:" + edge)
                    element.set(qn("w:w"), "100")
                    element.set(qn("w:type"), "dxa")
                    margins.append(element)
                tc_properties.append(margins)
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), "E8EDF2" if row_index == 0 else
                            ("F7F8FA" if row_index % 2 == 0 else "FFFFFF"))
                tc_properties.append(shading)
                for p in cell.paragraphs:
                    p.paragraph_format.space_after = Pt(2)
                    p.paragraph_format.space_before = Pt(2)
                    for run in p.runs:
                        run.font.size = Pt(10)
                        run.font.bold = row_index == 0
        document.add_paragraph().paragraph_format.space_after = Pt(0)
        if len(rows) > limit:
            paragraph(f"本表列出前 {limit} 条，共 {len(rows)} 条；完整记录见对应分析的 CSV 和 JSON 成果。")

    first_title = document.add_heading(title, 0)
    for border in first_title._p.get_or_add_pPr().findall(qn("w:pBdr")):
        border.getparent().remove(border)
    for run in first_title.runs:
        run.font.color.rgb = RGBColor(0, 0, 0)
        run.font.underline = False
    paragraph(project)
    paragraph(f"生成时间（UTC）：{now()[:19].replace('T', ' ')}")
    table(["分析数", "来源解析作业", "测量记录"], [[
        len(analyses), len({job for item in analyses for job in item.measurement_job_ids}),
        len({identifier for item in analyses for identifier in item.measurement_ids}),
    ]])
    paragraph("本报告基于已保存的小区测量快照。统计结果用于描述当前样本；农学准确率、独立测试表现及因果关系需另行验证。")
    for index, analysis in enumerate(analyses, 1):
        document.add_heading(f"{index}  {analysis.title}", 1)
        result = analysis.result
        labels = result.trait_labels
        if analysis.observations:
            paragraph("观测：" + "、".join(
                f"{item.name}（{item.observed_at[:10]}）" for item in analysis.observations
            ))
        paragraph("指标：" + "、".join(
            f"{labels.get(trait, trait)}（{result.units.get(trait) or '无量纲'}）" for trait in result.traits
        ))
        count_label = "小区记录数" if analysis.kind in {"correlation", "distribution"} else "结果样本数"
        paragraph(f"{count_label}：{result.n}；缺失或质量排除：{result.excluded_count}")
        if analysis.kind == "correlation":
            paragraph(f"方法：{analysis.request.method}；缺失值按指标对排除。")
            table(["指标 X", "指标 Y", "相关系数", "p 值", "配对数"], [
                [labels.get(cell.x, cell.x), labels.get(cell.y, cell.y), cell.r, cell.p, cell.n]
                for cell in result.cells
                if result.traits.index(cell.x) < result.traits.index(cell.y)
            ])
        elif analysis.kind == "regression":
            target = analysis.request.target or ""
            paragraph(f"方法：{analysis.request.method}；因变量：{labels.get(target, target)}")
            table(["拟合样本", "R²", "RMSE", "截距"], [[result.n, result.r2, result.rmse, result.intercept]])
            table(["自变量", "系数"], [[labels.get(row.trait, row.trait), row.coefficient]
                                    for row in result.coefficients])
            paragraph("以上指标为样本内拟合结果，未执行独立留出测试。岭回归对自变量标准化后拟合，系数已还原到原始单位。")
            table(["小区编码", "实测值", "拟合值", "残差"], [
                [row.plot_code, row.actual, row.predicted, row.residual] for row in result.points
            ], limit=30)
        elif analysis.kind == "trend":
            paragraph(f"分组字段：{analysis.request.group_by}；跨观测以实验 ID 与小区编码对齐。标准差采用总体口径。")
            table(["日期", "分组", "均值", "标准差", "小区数"], [
                [row.date, row.group, row.mean, row.std, row.n] for row in result.trend_points
            ])
        elif analysis.kind == "distribution":
            paragraph(f"分组字段：{analysis.request.group_by}；分组数量包含缺失测量，均值与标准差仅使用有效值。")
            table(["分组", "小区数", "均值", "标准差", "范围"], [
                [row.label, row.count, row.mean, row.std,
                 f"{_number(row.minimum)} – {_number(row.maximum)}"] for row in result.groups
            ])
        elif analysis.kind == "screen":
            paragraph(f"已评估 {result.evaluated_count} 个完整样本，筛选得到 {result.n} 个小区。边界值包含在区间内。")
            table(["指标", "下限", "上限"], [[labels.get(row.trait, row.trait), row.minimum, row.maximum]
                                         for row in analysis.request.filters])
            table(["小区编码", "观测 ID"], [[row.plot_code, row.observation_id] for row in result.selected])
        elif analysis.kind == "geodetector":
            target = analysis.request.target or ""
            paragraph(f"因变量：{labels.get(target, target)}；分位数分层数：{analysis.request.strata_bins}")
            table(["因子", "q 值", "样本数", "实际分层数"], [
                [labels.get(row.factor, row.factor), row.q, row.n, row.strata_count] for row in result.factors
            ])
            if result.interactions:
                table(["交互因子", "q 值", "样本数"], [
                    [" × ".join(labels.get(key, key) for key in row.factors), row.q, row.n]
                    for row in result.interactions
                ])
        if result.warnings:
            document.add_heading("质量与解释边界", 2)
            for warning in result.warnings:
                paragraph(warning)
        document.add_heading("结果溯源", 2)
        reference(f"分析 ID：{analysis.id}\n计算作业：{analysis.job_id}")
        reference("来源解析作业：\n" + "\n".join(analysis.measurement_job_ids))
        reference("输入快照 SHA-256：\n" + analysis.snapshot_sha256[:32] + "\n" + analysis.snapshot_sha256[32:])
        reference("成果文件：\n" + "\n".join(analysis.files))
    decision_labels = {"candidate": "候选", "keep": "保留", "reject": "淘汰", "review": "待复查"}
    for selection in selections or []:
        data = selection["data"]
        document.add_heading(data["name"], 1)
        by_stage = data["comparison_axis"] == "growth_stage_and_treatment"
        paragraph("描述统计按生育期与处理分层。同一小区在同一生育期的多次测量先取均值。"
                  if by_stage else "描述统计按观测与处理分层。")
        paragraph("标准差采用样本标准差，清单保存了规则结果、人工决定与各小区测量。")
        for observation in data["snapshot"]["observations"]:
            paragraph(f'{observation["name"]}（{observation["observed_at"][:10]}）')
        rows = []
        for entry in data["entries"]:
            decision = selection["decisions"].get(entry["id"], {}).get("data", {})
            for trait, summary in entry["traits"].items():
                rows.append([entry["label"], entry.get("growth_stage") if by_stage else entry["date"][:10], entry["treatment"],
                             data.get("labels", {}).get(trait, trait), summary["mean"], summary["n"],
                             decision_labels[decision.get("decision", entry["decision"])]])
        table(["材料或小区", "生育期" if by_stage else "日期", "处理", "指标", "均值", "有效小区", "决定"], rows)
        reference(f'鉴选清单 ID：{selection["id"]}\n快照 SHA-256：{data["snapshot_sha256"]}')
    if selection_chart:
        document.add_heading("决定分布", 2)
        document.add_picture(str(selection_chart), width=Inches(6.6))
        paragraph("图中从上到下依次为候选、保留、淘汰及待复查。")
    document.add_heading("复现与证据", 1)
    paragraph("报告同目录的 evidence.json 保存结果快照、来源作业、测量记录和文件校验值。")
    if analyses:
        paragraph("每项分析的 inputs.json 固化原测量快照，values.csv 提供可复核数据。")
    if selections:
        paragraph("selection.csv 保存完整鉴选清单，plots.geojson 保存对应的冻结边界和测量来源。")
    document.core_properties.title = title
    document.core_properties.subject = project
    document.core_properties.author = "作物表型参数解析平台"
    document.save(path)
