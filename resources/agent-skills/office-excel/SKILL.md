---
name: office-excel
description: Create Excel XLSX tables, trackers and analysis workbooks with typed values, readable sheets, formulas and explicit recalculation limits.
---

# Excel workbooks

Load `office_documents`. Use `create_office_document(format=xlsx)` for ordinary tables.
Each section becomes a worksheet; use unique names of at most 31 characters without
`[]:*?/\`. Headers and every data row must have matching widths. Keep identifiers such as
plot codes as text; numbers, zero and missing values must remain distinct. Never prefix user
text with `=` unless it is an intended formula. Formula strings use Excel invariant names.

For number formats, dates, charts, validation, conditional formatting or template edits use
`openpyxl` via `domain_compute` native Python, then `publish_office_document`. Dependencies
are already present. Use coherent headers, restrained colors, adequate widths, filters and
freeze panes. Keep units and data sources near their inputs. Do not fabricate missing data.
Preserve existing sheets, formulas, formatting and charts outside the requested changes.
Use formulas for derived values when users need editable inputs; test representative results
independently, including zero, blanks, duplicates and denominator errors.

openpyxl writes formulas but does NOT evaluate them. Structural publication and the in-app
preview do not establish native Excel recalculation or cached results. State that limitation
when formulas are present. Do not claim recalculation based on formula text or old cached values.
Use Excel/WPS externally for native formula validation when needed; don't open it autonomously.
Reopen the saved workbook, check all sheet names, data extents, formulas and key values before
publishing. Deliver the registered artifact, not just a filesystem path.

Source adaptation: Codex spreadsheets skill data typing, review and formula conventions
(2026-11-18); uses YZPT's installed openpyxl instead of Codex-only artifact runtime.
