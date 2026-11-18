---
name: office-pdf
description: Generate and inspect PDF documents with Chinese text, flowing paragraphs, repeating table headers and explicit visual verification.
---

# PDF documents

Load `office_documents`. For ordinary text/table PDF files, use
`create_office_document(format=pdf)`. Chinese fonts, text wrapping and repeated table headers
are built in. Use the provided content and facts; do not invent citations or source data.

For complex layouts use the installed reportlab with Platypus via native Python and publish
with `publish_office_document`. Register a Chinese font before writing text. Escape text for
Paragraph XML. Use flowables, margins and repeated table headers; do not place long paragraphs
with fixed y coordinates. Respect page width. For very wide tables use landscape pages or
split the table without dropping columns. ReportLab does not convert DOCX or XLSX files;
do not rename a file or use pypdf to pretend conversion is complete.

Use pypdf for page counts/text extraction and pypdfium2 for page rasterization. For visual
review render pages and use the available image inspection tool; check Chinese glyphs, clipping,
tables and page breaks. The software PDF viewer also displays the actual PDF pages. Distinguish
structural checks from actual visual review. Never say you reviewed pages you didn't inspect.
Encrypted, empty or unreadable files must be repaired before delivery. Save a new version,
publish it, and return the registered artifact. No external converter is required for a new PDF.

Source adaptation: Codex PDF skill's create/inspect/render principles (2026-11-18);
uses bundled native Python libraries rather than a container or global executables.
