"""Render validated OpenUI Lang surfaces into crisp high-DPI PNG images for WeChat channel delivery.

Desktop conversations continue rendering live interactive OpenUI surfaces in Vue; this module is used
exclusively when delivering Personal Bot outputs over external messaging channels (WeChat iLink) that
cannot host interactive OpenUI components.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont

from ..core import UserError, inside
from ..db import Workspace
from .attachments import Attachments
from .openui import SurfaceView
from .openui_lang import Call, OpenUiInvalid, Program, Ref, library, parse_program
from .private_paths import is_private_agent_path

SCALE = 2  # 2x Retina DPI for crisp mobile WeChat viewing
BASE_WIDTH = 680
WIDE_TABLE_WIDTH = 860
OUTER_PAD = 12
SHEET_PAD_X = 20
SHEET_PAD_Y = 18

# Mineral Light palette (matches YZPT desktop light theme)
COL_CANVAS = "#F3F6F4"
COL_SHEET = "#FFFFFF"
COL_BORDER = "#DCE5E0"
COL_DIVIDER = "#E4ECE8"
COL_TEXT = "#182620"
COL_MUTED = "#5A6D65"
COL_FAINT = "#889A92"
COL_SUBTLE = "#F4F7F5"
COL_HEADER_BG = "#EFF4F1"
COL_ZEBRA_BG = "#F9FCFA"
COL_ACCENT = "#1F7A55"
COL_ACCENT_SOFT = "#E7F4EE"
COL_ACCENT_BORDER = "#BFE0CF"
COL_WARN = "#B86E14"
COL_WARN_SOFT = "#FDF3E4"
COL_DANGER = "#C43C35"
COL_DANGER_SOFT = "#FCECEB"

SKIP_COMPONENTS = {"ClassicLink", "ClassicResultLink", "EntityLink", "ModelOpsTask", "BotDelegations"}
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__")


def _px(logical: float) -> int:
    return int(round(logical * SCALE))


@lru_cache(maxsize=1)
def _font_candidates() -> tuple[list[Path], list[Path]]:
    dirs: list[Path] = []
    if windir := os.environ.get("WINDIR"):
        dirs.append(Path(windir) / "Fonts")
    dirs.extend([
        Path("C:/Windows/Fonts"),
        Path("/System/Library/Fonts"),
        Path("/System/Library/Fonts/Supplemental"),
        Path("/Library/Fonts"),
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
    ])
    regular_names = (
        "msyh.ttc",
        "msyh.ttf",
        "PingFang.ttc",
        "Hiragino Sans GB.ttc",
        "simhei.ttf",
        "simsun.ttc",
        "STHeiti Light.ttc",
        "NotoSansCJK-Regular.ttc",
        "NotoSansSC-Regular.otf",
        "WenQuanYiMicroHei.ttc",
        "arialuni.ttf",
        "segoeui.ttf",
    )
    bold_names = (
        "msyhbd.ttc",
        "msyhbd.ttf",
        "PingFang.ttc",
        "simhei.ttf",
        "NotoSansCJK-Bold.ttc",
        "NotoSansSC-Bold.otf",
        "WenQuanYiMicroHei.ttc",
        "segoeuib.ttf",
    )
    existing_dirs = [d for d in dirs if d.is_dir()]
    reg_paths: list[Path] = []
    bold_paths: list[Path] = []
    for folder in existing_dirs:
        for name in regular_names:
            candidate = folder / name
            if candidate.is_file() and candidate not in reg_paths:
                reg_paths.append(candidate)
        for name in bold_names:
            candidate = folder / name
            if candidate.is_file() and candidate not in bold_paths:
                bold_paths.append(candidate)
    return reg_paths, bold_paths


@lru_cache(maxsize=64)
def _font(logical_size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = _px(logical_size)
    reg_paths, bold_paths = _font_candidates()
    pool = [*bold_paths, *reg_paths] if bold else reg_paths
    for path in pool:
        try:
            return ImageFont.truetype(str(path), size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


@lru_cache(maxsize=1)
def _measure_draw() -> ImageDraw.ImageDraw:
    scratch = Image.new("RGB", (8, 8), COL_SHEET)
    return ImageDraw.Draw(scratch)


def _text_width(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> float:
    if not text:
        return 0.0
    try:
        return float(_measure_draw().textlength(text, font=font))
    except Exception:
        box = font.getbbox(text)
        return float(box[2] - box[0])


def _line_height(logical_size: int, factor: float = 1.48) -> int:
    return int(round(_px(logical_size) * factor))


def _clean_inline_markdown(text: str) -> str:
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _MD_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_BOLD_RE.sub(lambda m: m.group(1) or m.group(2) or "", cleaned)
    cleaned = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", cleaned)
    return cleaned


def _wrap_paragraph(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_px: int) -> list[str]:
    if not text:
        return [""]
    max_px = max(max_px, _px(32))
    lines: list[str] = []
    current = ""
    current_w = 0.0
    # Tokenize so ASCII words stay together when possible while CJK wraps per character.
    tokens = re.findall(r"[A-Za-z0-9_./:-]+|\s+|.", text)
    for tok in tokens:
        tok_w = _text_width(tok, font)
        if not current:
            if tok.isspace():
                continue
            if tok_w <= max_px:
                current = tok
                current_w = tok_w
            else:
                for ch in tok:
                    ch_w = _text_width(ch, font)
                    if current and current_w + ch_w > max_px:
                        lines.append(current.rstrip())
                        current = ch
                        current_w = ch_w
                    else:
                        current += ch
                        current_w += ch_w
        elif current_w + tok_w <= max_px:
            current += tok
            current_w += tok_w
        else:
            lines.append(current.rstrip())
            if tok.isspace():
                current = ""
                current_w = 0.0
            elif tok_w <= max_px:
                current = tok
                current_w = tok_w
            else:
                current = ""
                current_w = 0.0
                for ch in tok:
                    ch_w = _text_width(ch, font)
                    if current and current_w + ch_w > max_px:
                        lines.append(current.rstrip())
                        current = ch
                        current_w = ch_w
                    else:
                        current += ch
                        current_w += ch_w
    if current or not lines:
        lines.append(current.rstrip())
    return lines


def _wrap_multiline(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_px: int) -> list[str]:
    result: list[str] = []
    for raw_line in text.replace("\r\n", "\n").split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            if result and result[-1] != "":
                result.append("")
            continue
        # Normalize headings / bullets
        if stripped.startswith("#"):
            stripped = stripped.lstrip("#").strip()
        elif re.match(r"^[-*+]\s+", stripped):
            stripped = "• " + re.sub(r"^[-*+]\s+", "", stripped)
        stripped = _clean_inline_markdown(stripped)
        result.extend(_wrap_paragraph(stripped, font, max_px))
    while result and result[-1] == "":
        result.pop()
    return result or [""]


@dataclass
class _Box:
    width: int  # physical px
    height: int  # physical px
    paint: Callable[[Image.Image, ImageDraw.ImageDraw, int, int], None]


class _SurfaceRenderer:
    def __init__(
        self,
        program: Program,
        workspaces: Sequence[Workspace] = (),
        fallback_resolver: Callable[[str], Path] | None = None,
    ):
        self.lib = library()
        self.statements = program.statements
        self.root = program.root
        self.workspaces = list(workspaces)
        self.fallback_resolver = fallback_resolver

    def resolve(self, value: Any, seen: tuple[str, ...] = ()) -> Any:
        while isinstance(value, Ref):
            if value.name in seen or value.name not in self.statements:
                return None
            seen = (*seen, value.name)
            value = self.statements[value.name]
        if isinstance(value, list):
            return [self.resolve(item, seen) for item in value]
        return value

    def props_of(self, call: Call) -> dict[str, Any]:
        defn = self.lib.defs.get(call.name, {})
        names = list(defn.get("properties", {}))
        return {name: self.resolve(val) for name, val in zip(names, call.args)}

    def has_substantive_content(self, node: Any = None) -> bool:
        target = self.resolve(self.root if node is None else node)
        if isinstance(target, list):
            return any(self.has_substantive_content(item) for item in target)
        if not isinstance(target, Call) or target.builtin:
            return False
        if target.name in SKIP_COMPONENTS:
            return False
        if target.name == "Button":
            return self._button_open_url(target) is not None
        props = self.props_of(target)
        if target.name in {"Stack", "Card", "Dialog"}:
            return any(self.has_substantive_content(ch) for ch in (props.get("children") or []))
        if target.name == "Tabs":
            for tab in props.get("items") or []:
                if isinstance(tab, Call) and tab.name == "Tab":
                    t_props = self.props_of(tab)
                    if any(self.has_substantive_content(ch) for ch in (t_props.get("children") or [])):
                        return True
            return False
        return True

    def max_table_columns(self, node: Any = None) -> int:
        target = self.resolve(self.root if node is None else node)
        if isinstance(target, list):
            return max((self.max_table_columns(item) for item in target), default=0)
        if not isinstance(target, Call) or target.builtin:
            return 0
        props = self.props_of(target)
        if target.name == "Table":
            return len(props.get("columns") or [])
        if target.name in {"Stack", "Card", "Dialog"}:
            return max((self.max_table_columns(ch) for ch in (props.get("children") or [])), default=0)
        if target.name == "Tabs":
            best = 0
            for tab in props.get("items") or []:
                if isinstance(tab, Call) and tab.name == "Tab":
                    best = max(best, self.max_table_columns(self.props_of(tab).get("children") or []))
            return best
        return 0

    def _button_open_url(self, call: Call) -> str | None:
        props = self.props_of(call)
        action = props.get("action")
        steps = (
            self.resolve(action.args[0])
            if isinstance(action, Call) and action.name == "Action" and action.args
            else [action]
        )
        if not isinstance(steps, list):
            return None
        for step in steps:
            step = self.resolve(step)
            if isinstance(step, Call) and step.builtin and step.name == "OpenUrl" and step.args:
                url = str(self.resolve(step.args[0]) or "").strip()
                if url.startswith(("http://", "https://")):
                    return url
        return None

    def layout_node(self, node: Any, max_w: int) -> _Box | None:
        node = self.resolve(node)
        if not isinstance(node, Call) or node.builtin or node.name in SKIP_COMPONENTS:
            return None
        props = self.props_of(node)
        name = node.name
        if name == "Stack":
            return self._layout_stack(props, max_w)
        if name == "Card":
            return self._layout_card(props, max_w)
        if name == "Text":
            return self._layout_text(props, max_w)
        if name == "Badge":
            return self._layout_badge(props, max_w)
        if name == "Metric":
            return self._layout_metric(props, max_w)
        if name == "Table":
            return self._layout_table(props, max_w)
        if name == "BarChart":
            return self._layout_barchart(props, max_w)
        if name == "Tabs":
            return self._layout_tabs(props, max_w)
        if name == "Dialog":
            return self._layout_dialog(props, max_w)
        if name == "Divider":
            return self._layout_divider(max_w)
        if name == "Button":
            url = self._button_open_url(node)
            if not url:
                return None
            label = str(props.get("label") or "链接")
            return self._layout_text({"text": f"{label}：{url}", "variant": "caption"}, max_w)
        if name == "Form":
            return self._layout_form(props, max_w)
        if name in {"TextField", "Checkbox", "Choice", "Slider", "DateInput"}:
            return self._layout_field(name, props, max_w)
        if name == "Image":
            return self._layout_image(props, max_w)
        if name == "ModelCandidate":
            return self._layout_model_candidate(props, max_w)
        return None

    def _layout_stack(self, props: dict[str, Any], max_w: int) -> _Box | None:
        children_raw = [self.resolve(ch) for ch in (props.get("children") or [])]
        direction = props.get("direction") or "column"
        gap = _px(10)

        if direction == "row":
            # Measure children with intrinsic/shared widths and wrap across rows if needed.
            valid_calls = [ch for ch in children_raw if isinstance(ch, Call) and not ch.builtin and ch.name not in SKIP_COMPONENTS]
            if not valid_calls:
                return None
            all_metrics = all(ch.name == "Metric" for ch in valid_calls)
            boxes: list[_Box] = []
            if all_metrics:
                cols = min(len(valid_calls), 4)
                tile_w = max(_px(120), (max_w - gap * (cols - 1)) // cols)
                for ch in valid_calls:
                    b = self._layout_metric(self.props_of(ch), tile_w, fixed_w=tile_w)
                    if b:
                        boxes.append(b)
            else:
                for ch in valid_calls:
                    b = self.layout_node(ch, max_w)
                    if b:
                        boxes.append(b)
            if not boxes:
                return None

            rows: list[list[_Box]] = []
            cur_row: list[_Box] = []
            cur_w = 0
            for b in boxes:
                needed = b.width if not cur_row else cur_w + gap + b.width
                if cur_row and needed > max_w:
                    rows.append(cur_row)
                    cur_row = [b]
                    cur_w = b.width
                else:
                    cur_row.append(b)
                    cur_w = needed
            if cur_row:
                rows.append(cur_row)

            row_heights = [max(item.height for item in r) for r in rows]
            total_h = sum(row_heights) + gap * (len(rows) - 1)
            used_w = max(sum(item.width for item in r) + gap * (len(r) - 1) for r in rows)

            def paint_row(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
                cy = y
                for r, rh in zip(rows, row_heights):
                    cx = x
                    for item in r:
                        item.paint(img, draw, cx, cy)
                        cx += item.width + gap
                    cy += rh + gap

            return _Box(width=min(max_w, used_w if not all_metrics else max_w), height=total_h, paint=paint_row)

        boxes = [b for ch in children_raw if (b := self.layout_node(ch, max_w)) is not None]
        if not boxes:
            return None
        total_h = sum(b.height for b in boxes) + gap * (len(boxes) - 1)

        def paint_col(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            cy = y
            for b in boxes:
                b.paint(img, draw, x, cy)
                cy += b.height + gap

        return _Box(width=max_w, height=total_h, paint=paint_col)

    def _layout_card(self, props: dict[str, Any], max_w: int) -> _Box | None:
        pad_x, pad_y = _px(14), _px(12)
        inner_w = max(_px(80), max_w - pad_x * 2)
        title = str(props.get("title") or "").strip()
        inner_stack = self._layout_stack({"children": props.get("children") or [], "direction": "column"}, inner_w)
        if inner_stack is None and not title:
            return None

        title_font = _font(14, bold=True)
        title_lines = _wrap_multiline(title, title_font, inner_w) if title else []
        title_lh = _line_height(14, 1.4)
        title_h = len(title_lines) * title_lh + (_px(8) if inner_stack and title_lines else 0)
        body_h = inner_stack.height if inner_stack else 0
        total_h = pad_y * 2 + title_h + body_h

        def paint(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            draw.rounded_rectangle(
                [x, y, x + max_w, y + total_h],
                radius=_px(10),
                fill=COL_SHEET,
                outline=COL_BORDER,
                width=max(1, _px(1)),
            )
            cy = y + pad_y
            for line in title_lines:
                draw.text((x + pad_x, cy), line, font=title_font, fill=COL_TEXT)
                cy += title_lh
            if title_lines and inner_stack:
                cy += _px(8)
            if inner_stack:
                inner_stack.paint(img, draw, x + pad_x, cy)

        return _Box(width=max_w, height=total_h, paint=paint)

    def _layout_text(self, props: dict[str, Any], max_w: int) -> _Box:
        raw = str(props.get("text") or "")
        variant = props.get("variant") or "body"
        if variant == "heading":
            size, bold, color, factor = 17, True, COL_TEXT, 1.42
        elif variant == "title":
            size, bold, color, factor = 15, True, COL_TEXT, 1.45
        elif variant == "caption":
            size, bold, color, factor = 12, False, COL_MUTED, 1.48
        else:
            size, bold, color, factor = 13, False, COL_TEXT, 1.56
        font = _font(size, bold=bold)
        lh = _line_height(size, factor)
        lines = _wrap_multiline(raw, font, max_w)
        para_gap = _px(4)
        height = sum((para_gap if line == "" else lh) for line in lines)

        def paint(_img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            cy = y
            for line in lines:
                if line == "":
                    cy += para_gap
                else:
                    draw.text((x, cy), line, font=font, fill=color)
                    cy += lh

        return _Box(width=max_w, height=max(lh, height), paint=paint)

    @staticmethod
    def _tone_colors(tone: str | None) -> tuple[str, str]:
        if tone == "success":
            return COL_ACCENT_SOFT, COL_ACCENT
        if tone == "warning":
            return COL_WARN_SOFT, COL_WARN
        if tone == "danger":
            return COL_DANGER_SOFT, COL_DANGER
        return COL_SUBTLE, COL_MUTED

    def _layout_badge(self, props: dict[str, Any], max_w: int) -> _Box:
        text = _clean_inline_markdown(str(props.get("text") or "")).strip()
        bg, fg = self._tone_colors(props.get("tone"))
        font = _font(11, bold=True)
        pad_x, pad_y = _px(8), _px(3)
        tw = int(_text_width(text, font))
        w = min(max_w, tw + pad_x * 2)
        h = _line_height(11, 1.35) + pad_y * 2

        def paint(_img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            draw.rounded_rectangle([x, y, x + w, y + h], radius=_px(6), fill=bg)
            draw.text((x + pad_x, y + pad_y), text, font=font, fill=fg)

        return _Box(width=w, height=h, paint=paint)

    def _layout_metric(self, props: dict[str, Any], max_w: int, *, fixed_w: int | None = None) -> _Box:
        label = _clean_inline_markdown(str(props.get("label") or "")).strip()
        val_raw = props.get("value")
        val_str = "—" if val_raw is None else str(val_raw)
        unit = str(props.get("unit") or "").strip()
        tone = props.get("tone")
        _, tone_fg = self._tone_colors(tone)
        val_color = tone_fg if tone in {"success", "warning", "danger"} else COL_TEXT

        val_font = _font(21, bold=True)
        unit_font = _font(12, bold=False)
        lbl_font = _font(12, bold=False)
        pad_x, pad_y = _px(12), _px(10)

        val_w = int(_text_width(val_str, val_font))
        unit_w = int(_text_width(unit, unit_font)) + (_px(4) if unit else 0)
        lbl_w = int(_text_width(label, lbl_font))
        intrinsic = max(_px(118), val_w + unit_w + pad_x * 2, lbl_w + pad_x * 2)
        w = fixed_w if fixed_w is not None else min(max_w, intrinsic)

        inner_w = max(_px(40), w - pad_x * 2)
        lbl_lines = _wrap_paragraph(label, lbl_font, inner_w)
        val_lh = _line_height(21, 1.28)
        lbl_lh = _line_height(12, 1.35)
        h = pad_y * 2 + val_lh + _px(3) + len(lbl_lines) * lbl_lh

        def paint(_img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            draw.rounded_rectangle(
                [x, y, x + w, y + h],
                radius=_px(10),
                fill=COL_SUBTLE,
                outline=COL_BORDER,
                width=max(1, _px(1)),
            )
            vx = x + pad_x
            vy = y + pad_y
            draw.text((vx, vy), val_str, font=val_font, fill=val_color)
            if unit:
                ux = min(x + w - pad_x - int(_text_width(unit, unit_font)), vx + val_w + _px(4))
                draw.text((ux, vy + _px(8)), unit, font=unit_font, fill=COL_MUTED)
            ly = vy + val_lh + _px(3)
            for line in lbl_lines:
                draw.text((vx, ly), line, font=lbl_font, fill=COL_MUTED)
                ly += lbl_lh

        return _Box(width=w, height=h, paint=paint)

    def _layout_table(self, props: dict[str, Any], max_w: int) -> _Box | None:
        raw_cols = props.get("columns") or []
        raw_rows = props.get("rows") or []
        caption = str(props.get("caption") or "").strip()
        if not raw_cols:
            return None

        col_specs: list[tuple[str, str, bool]] = []
        for col in raw_cols:
            col = self.resolve(col)
            if isinstance(col, Call) and col.name == "Col":
                cprops = self.props_of(col)
                lbl = str(cprops.get("label") or "")
                unit = str(cprops.get("unit") or "").strip()
                fmt = str(cprops.get("format") or "text")
                header = f"{lbl} ({unit})" if unit and f"({unit})" not in lbl else lbl
                col_specs.append((header, fmt, False))
            else:
                col_specs.append((str(col or ""), "text", False))

        ncols = len(col_specs)
        norm_rows: list[list[str]] = []
        numeric_col = [True] * ncols
        has_num_sample = [False] * ncols

        for row in raw_rows:
            row = self.resolve(row) or []
            formatted_row: list[str] = []
            for idx in range(ncols):
                cell = row[idx] if idx < len(row) else None
                fmt = col_specs[idx][1]
                if cell is None or cell == "":
                    formatted_row.append("—")
                elif isinstance(cell, bool):
                    numeric_col[idx] = False
                    formatted_row.append("是" if cell else "否")
                elif isinstance(cell, (int, float)):
                    has_num_sample[idx] = True
                    if isinstance(cell, float) and not cell.is_integer():
                        formatted_row.append(f"{cell:.4g}" if abs(cell) < 0.01 else f"{cell:,.3f}".rstrip("0").rstrip("."))
                    else:
                        formatted_row.append(f"{int(cell):,}" if abs(cell) >= 10000 else str(cell))
                else:
                    s = _clean_inline_markdown(str(cell)).strip()
                    if fmt == "link" and s.startswith(("http://", "https://")):
                        host = urlsplit(s).hostname or "来源链接"
                        s = host.removeprefix("www.")
                    if not re.fullmatch(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?%?", s):
                        numeric_col[idx] = False
                    else:
                        has_num_sample[idx] = True
                    formatted_row.append(s or "—")
            norm_rows.append(formatted_row)

        is_num = [numeric_col[i] and has_num_sample[i] for i in range(ncols)]

        head_font = _font(12, bold=True)
        cell_font = _font(12, bold=False)
        cap_font = _font(11, bold=False)
        cell_pad_x = _px(10)
        cell_pad_y = _px(8)
        min_col_w = max(_px(52), max_w // max(ncols * 3, 4))

        # Desired natural width per column (capped so one verbose column never starves the rest).
        desired: list[float] = []
        for idx in range(ncols):
            hw = _text_width(col_specs[idx][0], head_font) + cell_pad_x * 2 + _px(4)
            cw = max(
                (_text_width(r[idx], cell_font) + cell_pad_x * 2 + _px(4) for r in norm_rows),
                default=float(min_col_w),
            )
            cap_w = max_w * (0.48 if ncols >= 3 else 0.68)
            desired.append(max(float(min_col_w), min(cap_w, max(hw, cw))))

        total_desired = sum(desired) or 1.0
        if total_desired <= max_w:
            extra = max_w - total_desired
            col_widths = [int(round(w + extra * (w / total_desired))) for w in desired]
        else:
            col_widths = [max(min_col_w, int(round(max_w * (w / total_desired)))) for w in desired]
        # Fix rounding drift so sum(col_widths) == max_w
        drift = max_w - sum(col_widths)
        if col_widths:
            col_widths[-1] = max(_px(40), col_widths[-1] + drift)

        lh = _line_height(12, 1.42)
        head_wrapped = [
            _wrap_paragraph(col_specs[i][0], head_font, max(_px(24), col_widths[i] - cell_pad_x * 2))
            for i in range(ncols)
        ]
        head_h = max(len(lines) for lines in head_wrapped) * lh + cell_pad_y * 2

        rows_wrapped: list[tuple[list[list[str]], int]] = []
        for r in norm_rows:
            wrapped_cells = [
                _wrap_multiline(r[i], cell_font, max(_px(24), col_widths[i] - cell_pad_x * 2))
                for i in range(ncols)
            ]
            rh = max(len(lines) for lines in wrapped_cells) * lh + cell_pad_y * 2
            rows_wrapped.append((wrapped_cells, rh))

        table_h = head_h + sum(rh for _, rh in rows_wrapped)
        cap_lines = _wrap_paragraph(caption, cap_font, max_w) if caption else []
        cap_lh = _line_height(11, 1.4)
        cap_h = (_px(6) + len(cap_lines) * cap_lh) if cap_lines else 0
        total_h = table_h + cap_h

        def paint(_img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            # Table background & header band
            radius = _px(9)
            draw.rounded_rectangle([x, y, x + max_w, y + table_h], radius=radius, fill=COL_SHEET, outline=COL_BORDER, width=max(1, _px(1)))
            draw.rounded_rectangle([x, y, x + max_w, y + head_h], radius=radius, fill=COL_HEADER_BG)
            if rows_wrapped:
                draw.rectangle([x + 1, y + head_h - radius, x + max_w - 1, y + head_h], fill=COL_HEADER_BG)
            draw.line([(x, y + head_h), (x + max_w, y + head_h)], fill=COL_BORDER, width=max(1, _px(1)))

            # Header text
            cx = x
            for i, lines in enumerate(head_wrapped):
                cw = col_widths[i]
                ty = y + cell_pad_y
                for line in lines:
                    if is_num[i]:
                        tw = int(_text_width(line, head_font))
                        tx = max(cx + cell_pad_x, cx + cw - cell_pad_x - tw)
                    else:
                        tx = cx + cell_pad_x
                    draw.text((tx, ty), line, font=head_font, fill=COL_MUTED)
                    ty += lh
                cx += cw

            # Rows
            ry = y + head_h
            for r_idx, (wrapped_cells, rh) in enumerate(rows_wrapped):
                if r_idx % 2 == 1:
                    bottom_inset = radius // 2 if r_idx == len(rows_wrapped) - 1 else 0
                    draw.rectangle(
                        [x + _px(1), ry + _px(1), x + max_w - _px(1), ry + rh - bottom_inset],
                        fill=COL_ZEBRA_BG,
                    )
                if r_idx > 0:
                    draw.line([(x, ry), (x + max_w, ry)], fill=COL_DIVIDER, width=max(1, _px(1)))
                cx = x
                for i, lines in enumerate(wrapped_cells):
                    cw = col_widths[i]
                    ty = ry + cell_pad_y
                    for line in lines:
                        color = COL_FAINT if line == "—" else COL_TEXT
                        if is_num[i] and line != "—":
                            tw = int(_text_width(line, cell_font))
                            tx = max(cx + cell_pad_x, cx + cw - cell_pad_x - tw)
                        else:
                            tx = cx + cell_pad_x
                        draw.text((tx, ty), line, font=cell_font, fill=color)
                        ty += lh
                    cx += cw
                ry += rh

            # Outer crisp border pass
            draw.rounded_rectangle([x, y, x + max_w, y + table_h], radius=radius, outline=COL_BORDER, width=max(1, _px(1)))

            if cap_lines:
                cy = y + table_h + _px(6)
                for line in cap_lines:
                    draw.text((x, cy), line, font=cap_font, fill=COL_MUTED)
                    cy += cap_lh

        return _Box(width=max_w, height=total_h, paint=paint)

    def _layout_barchart(self, props: dict[str, Any], max_w: int) -> _Box | None:
        labels = [str(item) for item in (props.get("labels") or [])]
        values = [float(item or 0) for item in (props.get("values") or [])]
        if not labels or len(labels) != len(values):
            return None
        unit = str(props.get("unit") or "").strip()
        caption = str(props.get("caption") or "").strip()
        explicit_max = props.get("max")
        scale_max = float(explicit_max) if isinstance(explicit_max, (int, float)) and explicit_max > 0 else max([abs(v) for v in values] + [1.0])

        lbl_font = _font(12, bold=False)
        val_font = _font(12, bold=True)
        cap_font = _font(12, bold=True)

        val_texts = [
            (f"{v:.3g}" if isinstance(v, float) and not v.is_integer() else str(int(v))) + (f" {unit}" if unit else "")
            for v in values
        ]
        lbl_col_w = min(int(max_w * 0.34), max(int(_text_width(lb, lbl_font)) for lb in labels) + _px(10))
        val_col_w = max(int(_text_width(vt, val_font)) for vt in val_texts) + _px(10)
        bar_col_w = max(_px(80), max_w - lbl_col_w - val_col_w - _px(16))

        row_h = _px(26)
        row_gap = _px(6)
        cap_lh = _line_height(12, 1.4)
        cap_h = (cap_lh + _px(6)) if caption else 0
        pad = _px(12)
        total_h = pad * 2 + cap_h + len(labels) * row_h + max(0, len(labels) - 1) * row_gap

        def paint(_img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            draw.rounded_rectangle([x, y, x + max_w, y + total_h], radius=_px(10), fill=COL_SHEET, outline=COL_BORDER, width=max(1, _px(1)))
            cy = y + pad
            if caption:
                draw.text((x + pad, cy), caption, font=cap_font, fill=COL_TEXT)
                cy += cap_h
            bar_x = x + pad + lbl_col_w
            for lb, val, vt in zip(labels, values, val_texts):
                # Truncate label cleanly if needed
                disp_lb = lb
                while disp_lb and _text_width(disp_lb, lbl_font) > lbl_col_w - _px(8):
                    disp_lb = disp_lb[:-1]
                if disp_lb != lb:
                    disp_lb = disp_lb.rstrip() + "…"
                draw.text((x + pad, cy + _px(4)), disp_lb, font=lbl_font, fill=COL_TEXT)

                track_y0 = cy + _px(7)
                track_y1 = track_y0 + _px(12)
                draw.rounded_rectangle([bar_x, track_y0, bar_x + bar_col_w, track_y1], radius=_px(6), fill=COL_SUBTLE)
                ratio = max(0.0, min(1.0, abs(val) / scale_max))
                fill_w = max(_px(6), int(round(bar_col_w * ratio))) if val != 0 else 0
                if fill_w > 0:
                    draw.rounded_rectangle([bar_x, track_y0, bar_x + fill_w, track_y1], radius=_px(6), fill=COL_ACCENT)

                tw = int(_text_width(vt, val_font))
                draw.text((x + max_w - pad - tw, cy + _px(4)), vt, font=val_font, fill=COL_MUTED)
                cy += row_h + row_gap

        return _Box(width=max_w, height=total_h, paint=paint)

    def _layout_tabs(self, props: dict[str, Any], max_w: int) -> _Box | None:
        """Expand all Tabs vertically as titled sections so every tab is readable in a static WeChat image."""
        items = [self.resolve(item) for item in (props.get("items") or [])]
        sections: list[tuple[str, _Box]] = []
        pad_x, pad_y = _px(14), _px(12)
        inner_w = max(_px(80), max_w - pad_x * 2)
        for item in items:
            if not isinstance(item, Call) or item.name != "Tab":
                continue
            tprops = self.props_of(item)
            tab_title = str(tprops.get("title") or "").strip()
            body = self._layout_stack({"children": tprops.get("children") or [], "direction": "column"}, inner_w)
            if body is not None:
                sections.append((tab_title, body))
        if not sections:
            return None

        pill_font = _font(12, bold=True)
        pill_h = _line_height(12, 1.35) + _px(6)
        gap = _px(10)
        card_heights = [pad_y * 2 + pill_h + _px(8) + body.height for _, body in sections]
        total_h = sum(card_heights) + gap * (len(sections) - 1)

        def paint(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            cy = y
            for (tab_title, body), ch_h in zip(sections, card_heights):
                draw.rounded_rectangle(
                    [x, cy, x + max_w, cy + ch_h],
                    radius=_px(10),
                    fill=COL_SHEET,
                    outline=COL_BORDER,
                    width=max(1, _px(1)),
                )
                pw = min(inner_w, int(_text_width(tab_title, pill_font)) + _px(18))
                py = cy + pad_y
                draw.rounded_rectangle([x + pad_x, py, x + pad_x + pw, py + pill_h], radius=_px(6), fill=COL_ACCENT_SOFT)
                draw.text((x + pad_x + _px(9), py + _px(3)), tab_title, font=pill_font, fill=COL_ACCENT)
                body.paint(img, draw, x + pad_x, py + pill_h + _px(8))
                cy += ch_h + gap

        return _Box(width=max_w, height=total_h, paint=paint)

    def _layout_dialog(self, props: dict[str, Any], max_w: int) -> _Box | None:
        title = str(props.get("title") or props.get("label") or "").strip()
        return self._layout_card({"title": title, "children": props.get("children") or []}, max_w)

    def _layout_divider(self, max_w: int) -> _Box:
        h = _px(10)

        def paint(_img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            mid = y + h // 2
            draw.line([(x, mid), (x + max_w, mid)], fill=COL_DIVIDER, width=max(1, _px(1)))

        return _Box(width=max_w, height=h, paint=paint)

    def _layout_form(self, props: dict[str, Any], max_w: int) -> _Box | None:
        fields = [self.resolve(f) for f in (props.get("fields") or [])]
        boxes = [b for f in fields if isinstance(f, Call) and (b := self._layout_field(f.name, self.props_of(f), max_w - _px(24))) is not None]
        if not boxes:
            return None
        pad = _px(12)
        gap = _px(8)
        total_h = pad * 2 + sum(b.height for b in boxes) + gap * (len(boxes) - 1)

        def paint(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            draw.rounded_rectangle([x, y, x + max_w, y + total_h], radius=_px(10), fill=COL_SUBTLE, outline=COL_BORDER, width=max(1, _px(1)))
            cy = y + pad
            for b in boxes:
                b.paint(img, draw, x + pad, cy)
                cy += b.height + gap

        return _Box(width=max_w, height=total_h, paint=paint)

    def _layout_field(self, name: str, props: dict[str, Any], max_w: int) -> _Box | None:
        label = str(props.get("label") or props.get("name") or "").strip()
        if name == "Choice":
            opts = []
            selected = props.get("value")
            sel_set = set(selected) if isinstance(selected, list) else ({str(selected)} if selected is not None else set())
            for opt in props.get("options") or []:
                opt = self.resolve(opt)
                if isinstance(opt, Call) and opt.name == "Option":
                    oprops = self.props_of(opt)
                    olabel = str(oprops.get("label") or oprops.get("value") or "")
                    oval = str(oprops.get("value") or "")
                    opts.append(f"✓ {olabel}" if oval in sel_set else olabel)
            summary = f"{label}：" + (" / ".join(opts) if opts else "—")
            return self._layout_text({"text": summary, "variant": "caption"}, max_w)
        if name == "Checkbox":
            checked = bool(props.get("value"))
            return self._layout_text({"text": f"{'☑' if checked else '☐'} {label}", "variant": "caption"}, max_w)
        if name == "Slider":
            val = props.get("value")
            rng = f"{props.get('min')}–{props.get('max')}"
            txt = f"{label}：{val}（范围 {rng}）" if val is not None else f"{label}：{rng}"
            return self._layout_text({"text": txt, "variant": "caption"}, max_w)
        val = props.get("value") or props.get("placeholder") or "—"
        return self._layout_text({"text": f"{label}：{val}", "variant": "caption"}, max_w)

    def _resolve_image_bytes(self, src: str) -> bytes | None:
        if src.startswith("data:image/"):
            _, _, payload = src.partition(",")
            try:
                return base64.b64decode(payload)
            except Exception:
                return None
        kind, _, ident = src.partition(":")
        if not ident:
            return None
        for ws in self.workspaces:
            if ws.path is None:
                continue
            try:
                if kind == "attachment":
                    att_store = Attachments(ws)
                    path = att_store.path(att_store.get(ident))
                    if path.is_file() and not is_private_agent_path(path):
                        return path.read_bytes()
                elif kind == "artifact":
                    art = ws.get("artifact", ident).get("data") or {}
                    if rel := art.get("path_rel"):
                        path = inside(ws.require(), rel)
                        if path.is_file() and not is_private_agent_path(path):
                            return path.read_bytes()
            except (UserError, OSError, ValueError):
                continue
        if kind == "artifact" and self.fallback_resolver is not None:
            try:
                resolved = self.fallback_resolver(ident)
                if resolved.is_file() and not is_private_agent_path(resolved):
                    return resolved.read_bytes()
            except Exception:
                pass
        return None

    def _layout_image(self, props: dict[str, Any], max_w: int) -> _Box | None:
        src = str(props.get("src") or "").strip()
        desc = str(props.get("description") or "").strip()
        raw = self._resolve_image_bytes(src)
        cap_font = _font(11, bold=False)
        cap_lines = _wrap_paragraph(desc, cap_font, max_w) if desc else []
        cap_lh = _line_height(11, 1.4)
        cap_h = (_px(6) + len(cap_lines) * cap_lh) if cap_lines else 0

        if raw is None:
            return self._layout_text({"text": f"[图像：{desc or src}]", "variant": "caption"}, max_w)

        try:
            with Image.open(io.BytesIO(raw)) as loaded:
                rgb = loaded.convert("RGB")
                iw, ih = rgb.size
        except Exception:
            return self._layout_text({"text": f"[图像：{desc or src}]", "variant": "caption"}, max_w)

        max_img_h = _px(380)
        scale = min(max_w / max(1, iw), max_img_h / max(1, ih), 1.0)
        target_w = max(1, int(round(iw * scale)))
        target_h = max(1, int(round(ih * scale)))
        resized = rgb.resize((target_w, target_h), Image.Resampling.LANCZOS)
        total_h = target_h + cap_h

        def paint(img: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
            img.paste(resized, (x, y))
            draw.rounded_rectangle([x, y, x + target_w, y + target_h], radius=_px(8), outline=COL_BORDER, width=max(1, _px(1)))
            if cap_lines:
                cy = y + target_h + _px(6)
                for line in cap_lines:
                    draw.text((x, cy), line, font=cap_font, fill=COL_MUTED)
                    cy += cap_lh

        return _Box(width=max_w, height=total_h, paint=paint)

    def _layout_model_candidate(self, props: dict[str, Any], max_w: int) -> _Box:
        name = str(props.get("name") or "")
        family = str(props.get("family") or "")
        status = str(props.get("status") or "")
        mlabel = str(props.get("metricLabel") or "").strip()
        mval = str(props.get("metricValue") or "").strip()
        summary = f"**{name}**（{family} · {status}）" + (f" — {mlabel}: {mval}" if mlabel or mval else "")
        return self._layout_card({"children": [Call("Text", (summary, "body"))]}, max_w)


def render_surface_to_png(
    surface: SurfaceView,
    *,
    out_dir: Path,
    workspaces: Sequence[Workspace] = (),
    fallback_resolver: Callable[[str], Path] | None = None,
) -> Path | None:
    """Render one OpenUI `SurfaceView` into a PNG file for WeChat delivery.

    Returns `None` when the surface is deleted, invalid, or contains only desktop-only navigation
    links (`ClassicLink` / `ClassicResultLink` / follow-up `@ToAssistant` buttons).
    """
    if surface.deleted or not surface.program.strip():
        return None
    try:
        program = parse_program(surface.program)
    except OpenUiInvalid:
        return None

    renderer = _SurfaceRenderer(program, workspaces=workspaces, fallback_resolver=fallback_resolver)
    if not renderer.has_substantive_content():
        return None

    logical_w = WIDE_TABLE_WIDTH if renderer.max_table_columns() >= 6 else BASE_WIDTH
    sheet_w = _px(logical_w) - _px(OUTER_PAD) * 2
    inner_w = sheet_w - _px(SHEET_PAD_X) * 2

    root_box = renderer.layout_node(program.root, inner_w)
    if root_box is None:
        return None

    title = (surface.title or "").strip()
    title_font = _font(15, bold=True)
    title_lines = _wrap_paragraph(title, title_font, inner_w - _px(14)) if title else []
    title_lh = _line_height(15, 1.4)
    header_h = (len(title_lines) * title_lh + _px(12)) if title_lines else 0

    sheet_h = _px(SHEET_PAD_Y) * 2 + header_h + root_box.height
    canvas_w = _px(logical_w)
    canvas_h = sheet_h + _px(OUTER_PAD) * 2

    image = Image.new("RGB", (canvas_w, canvas_h), COL_CANVAS)
    draw = ImageDraw.Draw(image)

    sx, sy = _px(OUTER_PAD), _px(OUTER_PAD)
    draw.rounded_rectangle(
        [sx, sy, sx + sheet_w, sy + sheet_h],
        radius=_px(14),
        fill=COL_SHEET,
        outline=COL_BORDER,
        width=max(1, _px(1)),
    )

    cy = sy + _px(SHEET_PAD_Y)
    ix = sx + _px(SHEET_PAD_X)
    if title_lines:
        # Subtle chlorophyll accent bar beside surface title
        bar_h = len(title_lines) * title_lh - _px(4)
        draw.rounded_rectangle(
            [ix, cy + _px(3), ix + _px(4), cy + _px(3) + max(_px(12), bar_h)],
            radius=_px(2),
            fill=COL_ACCENT,
        )
        for line in title_lines:
            draw.text((ix + _px(11), cy), line, font=title_font, fill=COL_TEXT)
            cy += title_lh
        cy += _px(12)

    root_box.paint(image, draw, ix, cy)

    out_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(f"{surface.run_id}:{surface.surface_id}:{surface.version}:{surface.program}".encode("utf-8")).hexdigest()[:12]
    safe_sid = re.sub(r"[^A-Za-z0-9_.-]+", "_", surface.surface_id)[:36]
    out_path = out_dir / f"openui_{safe_sid}_{digest}.png"
    image.save(out_path, format="PNG", optimize=True)
    return out_path
