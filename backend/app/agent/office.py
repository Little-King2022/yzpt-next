"""Portable office authoring and structural validation for the native Harness."""
from __future__ import annotations

from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field, model_validator

from ..core import UserError, inside, uid
from .artifacts import register_file

OFFICE_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
}


def configure_word_fonts(document) -> None:
    """Set explicit fonts so Word themes cannot replace Chinese typography."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def set_fonts(properties, chinese: str, western: str) -> None:
        fonts = properties.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            properties.insert(0, fonts)
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme", "csTheme"):
            fonts.attrib.pop(qn("w:" + attribute), None)
        for attribute in ("ascii", "hAnsi", "cs"):
            fonts.set(qn("w:" + attribute), western)
        fonts.set(qn("w:eastAsia"), chinese)

    styles = document.styles.element
    defaults = styles.find(qn("w:docDefaults"))
    if defaults is None:
        defaults = OxmlElement("w:docDefaults")
        styles.insert(0, defaults)
    run_defaults = defaults.find(qn("w:rPrDefault"))
    if run_defaults is None:
        run_defaults = OxmlElement("w:rPrDefault")
        defaults.insert(0, run_defaults)
    properties = run_defaults.find(qn("w:rPr"))
    if properties is None:
        properties = OxmlElement("w:rPr")
        run_defaults.append(properties)
    set_fonts(properties, "宋体", "Times New Roman")
    for style in document.styles:
        heading = style.name in {"Title", "Subtitle"} or style.name.lower().startswith("heading")
        set_fonts(style.element.get_or_add_rPr(),
                  "微软雅黑" if heading else "宋体", "Arial" if heading else "Times New Roman")


class OfficeSection(BaseModel):
    heading: str = ""
    paragraphs: list[str] = Field(default_factory=list, max_length=2000)
    headers: list[str] = Field(default_factory=list, max_length=50)
    rows: list[list[str | int | float | None]] = Field(default_factory=list, max_length=10000)

    @model_validator(mode="before")
    @classmethod
    def normalize_array_envelopes(cls, value):
        # Some compatible providers emit XML-style `item` envelopes for JSON arrays.
        # Only unwrap this exact shape; do not infer headers, types or missing data.
        if not isinstance(value, dict):
            return value
        result = dict(value)
        def array(item):
            if isinstance(item, dict) and set(item) == {"item"}:
                content = item["item"]
                return content if isinstance(content, list) else [content]
            return item
        for key in ("paragraphs", "headers", "rows"):
            if key in result:
                result[key] = array(result[key])
        if isinstance(result.get("rows"), list):
            result["rows"] = [array(row) for row in result["rows"]]
        return result

    @model_validator(mode="after")
    def check_table_width(self):
        if self.rows and not self.headers:
            raise ValueError('表格必须单独提供 headers 数组，rows 只放数据行')
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError('rows 每行列数必须与 headers 一致')
        return self


class OfficeDocument(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    format: Literal["docx", "xlsx", "pdf"]
    title: str = Field(min_length=1, max_length=300)
    sections: list[OfficeSection] = Field(min_length=1, max_length=50)


def validate_office(path: Path) -> dict:
    if not path.is_file() or path.stat().st_size == 0:
        raise UserError("文档文件不存在或为空", "office_missing", 404)
    if path.stat().st_size > 25 * 1024 * 1024:
        raise UserError("文档超过 25 MB", "office_too_large", 413)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from docx import Document
        doc = Document(path)
        if not doc.paragraphs and not doc.tables:
            raise UserError("Word 文档没有内容", "office_empty")
        return {"paragraphs": len(doc.paragraphs), "tables": len(doc.tables),
                "text_sample": "\n".join(p.text for p in doc.paragraphs)[:3000],
                "table_sample": [[[cell.text[:200] for cell in row.cells[:20]]
                                  for row in table.rows[:12]] for table in doc.tables[:3]]}
    if suffix == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=False)
        try:
            return {"sheets": [{"name": sheet.title, "rows": sheet.max_row,
                                "columns": sheet.max_column,
                                "sample": [[str(v)[:200] if v is not None else None for v in row]
                                           for row in sheet.iter_rows(max_row=min(sheet.max_row, 12),
                                                                      max_col=min(sheet.max_column, 20), values_only=True)]}
                               for sheet in list(book)[:20]]}
        finally:
            book.close()
    if suffix == ".pdf":
        from pypdf import PdfReader
        doc = PdfReader(path)
        if doc.is_encrypted or not doc.pages:
            raise UserError("PDF 已加密或没有页面", "office_unreadable")
        return {"pages": len(doc.pages), "text_sample": "\n".join(
            (page.extract_text() or '')[:1500] for page in doc.pages[:3])[:3000]}
    raise UserError("仅支持 DOCX、XLSX 和 PDF", "office_format", 415)


def publish_office(workspace, run_id: str, path: Path) -> dict:
    try:
        checks = validate_office(path)
    except UserError:
        raise
    except Exception as exc:
        raise UserError("文档无法读取，请修复文件后重试", "office_invalid") from exc
    return register_file(workspace, run_id, path, "office_document") | {
        "checks": checks, "visual_review": "pending",
        "formula_recalculation": "not_performed" if path.suffix.lower() == ".xlsx" else None,
    }


def create_office(workspace, run_id: str, spec: OfficeDocument) -> dict:
    # Every attempt gets a new directory; neither a retry nor a locked open file is overwritten.
    if Path(spec.name).name != spec.name or any(c in spec.name for c in '<>:"/\\|?*'):
        raise UserError("文档名称不能包含路径或特殊字符", "office_name")
    root = inside(workspace.require(), f"results/agent/{run_id}/documents/{uid()}")
    root.mkdir(parents=True, exist_ok=True)
    path = root / (Path(spec.name).stem + "." + spec.format)
    if spec.format == "docx":
        from docx import Document
        from docx.shared import Cm, Pt
        doc = Document()
        configure_word_fonts(doc)
        section = doc.sections[0]
        section.page_width, section.page_height = Cm(21), Cm(29.7)
        section.top_margin = section.bottom_margin = Cm(2.2)
        normal = doc.styles["Normal"]
        normal.font.size = Pt(10.5)
        doc.add_heading(spec.title, 0)
        for item in spec.sections:
            if item.heading:
                doc.add_heading(item.heading, 1)
            for paragraph in item.paragraphs:
                doc.add_paragraph(paragraph)
            if item.headers:
                table = doc.add_table(rows=1, cols=len(item.headers))
                table.style = "Light Shading Accent 1"
                for cell, value in zip(table.rows[0].cells, item.headers):
                    cell.text = value
                for row in item.rows:
                    for cell, value in zip(table.add_row().cells, row):
                        cell.text = "" if value is None else str(value)
        doc.save(path)
    elif spec.format == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        book = Workbook()
        book.remove(book.active)
        for index, item in enumerate(spec.sections):
            label = item.heading or f"Sheet {index + 1}"
            if any(c in label for c in '[]:*?/\\') or len(label) > 31:
                raise UserError("工作表名称无效，须为 31 字以内且不含特殊字符", "office_sheet")
            sheet = book.create_sheet(label)
            sheet.append([spec.title])
            sheet["A1"].font = Font(size=18, bold=True, color="243A54")
            for paragraph in item.paragraphs:
                sheet.append([paragraph])
            if item.headers:
                sheet.append(item.headers)
                header_row = sheet.max_row
                for cell in sheet[header_row]:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="244A68")
                for row in item.rows:
                    sheet.append(row)
                sheet.freeze_panes = f"A{header_row + 1}"
                sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(item.headers))}{sheet.max_row}"
                for column in range(1, len(item.headers) + 1):
                    sheet.column_dimensions[get_column_letter(column)].width = 22
            sheet.sheet_view.showGridLines = False
        book.save(path)
    else:
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        styles = getSampleStyleSheet()
        for style in styles.byName.values():
            style.fontName = "STSong-Light"
            style.wordWrap = "CJK"
        story = [Paragraph(escape(spec.title), styles["Title"]), Spacer(1, 18)]
        for item in spec.sections:
            if item.heading:
                story.append(Paragraph(escape(item.heading), styles["Heading1"]))
            for paragraph in item.paragraphs:
                story.extend([Paragraph(escape(paragraph).replace("\n", "<br/>"), styles["BodyText"]), Spacer(1, 8)])
            if item.headers:
                data = [item.headers, *item.rows]
                table = Table([[Paragraph(escape("" if value is None else str(value)), styles["BodyText"])
                                for value in row] for row in data], repeatRows=1,
                              colWidths=[480 / len(item.headers)] * len(item.headers))
                table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9eff5")),
                                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                           ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
                story.extend([table, Spacer(1, 12)])
        SimpleDocTemplate(str(path), title=spec.title).build(story)
    return publish_office(workspace, run_id, path)
