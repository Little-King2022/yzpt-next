"""Bounded native document extraction for model tools (UI uses third-party viewers)."""
from __future__ import annotations

import io
import threading
from pathlib import Path

from ..core import UserError

PDF_LOCK = threading.RLock()


def read_office_text(path: Path, offset: int = 0) -> dict:
    offset = max(0, offset)
    if path.stat().st_size > 25 * 1024 * 1024:
        raise UserError("文档超过 25 MB，无法读取", "document_too_large", 413)
    if path.suffix.lower() == ".docx":
        from docx import Document
        from docx.text.paragraph import Paragraph

        chunks, length = [], 0
        for block in Document(path).iter_inner_content():
            parts = ([block.text] if isinstance(block, Paragraph) else
                     ("\t".join(cell.text for cell in row.cells[:50]) for row in block.rows))
            for text in parts:
                chunks.append(text)
                length += len(text) + 1
                if length > offset + 32000:
                    break
            if length > offset + 32000:
                break
        text = "\n".join(chunks)
        return {"text": text[offset:offset + 32000],
                "next_offset": offset + 32000 if len(text) > offset + 32000 else None}
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = book.worksheets[0]
            rows = list(sheet.iter_rows(min_row=offset + 1, max_row=offset + 101,
                                       max_col=min(sheet.max_column or 1, 50), values_only=True))
            name = sheet.title
        finally:
            book.close()
    else:
        import xlrd

        with xlrd.open_workbook(path, on_demand=True) as book:
            sheet = book.sheet_by_index(0)
            rows = [sheet.row_values(i, 0, min(sheet.ncols, 50))
                    for i in range(offset, min(sheet.nrows, offset + 101))]
            name = sheet.name
    return {"sheet": name, "rows": [[None if cell is None else str(cell)[:2000]
                                     for cell in row] for row in rows[:100]],
            "next_offset": offset + 100 if len(rows) > 100 else None}


def pdf_page(path: Path, page: int, max_side: int) -> bytes:
    """Render a PDF page for the model's vision input using PDFium."""
    import pypdfium2 as pdfium

    try:
        with PDF_LOCK, pdfium.PdfDocument(path) as document:
            if page < 1 or page > len(document):
                raise UserError("PDF 页码不存在", "preview_page_missing", 404)
            item = document[page - 1]
            try:
                bitmap = item.render(scale=max(64, min(max_side, 2048)) / max(item.get_size()))
                try:
                    output = io.BytesIO()
                    bitmap.to_pil().save(output, format="PNG")
                    return output.getvalue()
                finally:
                    bitmap.close()
            finally:
                item.close()
    except UserError:
        raise
    except Exception as error:
        raise UserError("无法读取该 PDF，文件可能损坏或已加密", "preview_failed", 422) from error


def read_powerpoint(path: Path, page_start: int = 1, page_end: int | None = None,
                    limit: int = 12000) -> dict:
    """Extract slide text in presentation order without resolving external relationships."""
    from posixpath import normpath
    from xml.etree import ElementTree
    from zipfile import BadZipFile, ZipFile

    if path.stat().st_size > 25 * 1024 * 1024:
        raise UserError("演示文稿超过 25 MB，无法读取", "document_too_large", 413)

    def xml(archive, member):
        with archive.open(member) as entry:
            data = entry.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024 or b"<!DOCTYPE" in data.upper().replace(b"\0", b""):
            raise ValueError("Unsupported presentation XML")
        return ElementTree.fromstring(data)

    try:
        with ZipFile(path) as archive:
            presentation = xml(archive, "ppt/presentation.xml")
            relations = xml(archive, "ppt/_rels/presentation.xml.rels")
            targets = {
                item.get("Id"): item.get("Target", "") for item in relations
                if item.get("Type", "").endswith("/slide") and item.get("TargetMode") != "External"
            }
            slides = []
            for item in presentation.findall("./{*}sldIdLst/{*}sldId"):
                relation = next((value for key, value in item.attrib.items() if key.endswith("}id")), "")
                target = targets.get(relation, "")
                member = normpath(target.lstrip("/") if target.startswith("/") else f"ppt/{target}")
                if not member.startswith("ppt/slides/") or not member.endswith(".xml"):
                    raise ValueError("Invalid slide relationship")
                slides.append(member)
            start = max(1, page_start)
            end = min(len(slides), page_end or start, start + 9)
            pages = []
            for number in range(start, end + 1):
                root = xml(archive, slides[number - 1])
                drawing = "http://schemas.openxmlformats.org/drawingml/2006/main"
                paragraphs = ["".join(node.text or "" for node in para.iter(f"{{{drawing}}}t"))
                              for para in root.iter(f"{{{drawing}}}p")]
                pages.append({"page": number, "text": "\n".join(filter(None, paragraphs))[:limit]})
            return {"pages": pages, "page_count": len(slides),
                    "next_page": end + 1 if pages and end < len(slides) else None}
    except (BadZipFile, KeyError, RuntimeError, ValueError, ElementTree.ParseError) as error:
        raise UserError("无法读取该演示文稿，文件可能损坏或已加密", "presentation_invalid", 422) from error
