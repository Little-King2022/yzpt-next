"""File attachments: ingestion and metadata are separate from model-context construction.

Registering a file stores it (or references it, for very large data) and records cheap header
metadata. The model only receives a lightweight reference; it chooses an inspection tool when the
content matters. A Shapefile is registered as one multi-file dataset with its companions.
"""

from __future__ import annotations

import base64
import hashlib
import io
import mimetypes
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import BinaryContent, ModelRetry, RunContext, ToolReturn
from pydantic_ai.toolsets import FunctionToolset

from ..core import UserError, inside, now, uid
from ..db import Workspace

AttachmentKind = Literal[
    "image", "raster", "pdf", "geojson", "shapefile", "vector", "table", "text", "audio", "other",
]
COPY_LIMIT = 256 * 1024 * 1024
UPLOAD_LIMIT = 25 * 1024 * 1024
SHAPEFILE_COMPANIONS = (".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".shp.xml", ".qmd")
SUFFIX_KIND: dict[str, AttachmentKind] = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image",
    ".bmp": "image", ".tif": "raster", ".tiff": "raster", ".img": "raster", ".pdf": "pdf",
    ".geojson": "geojson", ".shp": "shapefile", ".gpkg": "vector", ".kml": "vector",
    ".csv": "table", ".tsv": "table", ".xlsx": "table", ".txt": "text", ".md": "text",
    ".json": "text", ".log": "text", ".xml": "text", ".yaml": "text", ".yml": "text",
    ".docx": "text", ".pptx": "text", ".xls": "table", ".ini": "text", ".toml": "text",
    ".webm": "audio", ".wav": "audio", ".mp3": "audio", ".m4a": "audio", ".ogg": "audio",
}
BLOCKED_SUFFIXES = {".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".scr", ".lnk", ".com"}


class AttachmentMember(BaseModel):
    name: str
    size_bytes: int
    role: str = "primary"


class AttachmentView(BaseModel):
    id: str
    name: str
    kind: AttachmentKind
    media_type: str
    size_bytes: int
    storage: Literal["copied", "referenced"]
    path_rel: str | None = None
    source_path: str | None = None
    sha256: str | None = None
    members: list[AttachmentMember] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    summary: str = ""
    conversation_id: str | None = None
    run_ids: list[str] = Field(default_factory=list)
    origin: Literal["user", "agent"] = "user"
    created_at: str
    error: str | None = None


class AttachmentRegister(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(min_length=1, max_length=20)
    conversation_id: str | None = Field(default=None, max_length=128)


class AttachmentUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    media_type: str = Field(default="application/octet-stream", max_length=120)
    data_base64: str = Field(min_length=1, max_length=UPLOAD_LIMIT * 4 // 3 + 8)
    conversation_id: str | None = Field(default=None, max_length=128)


def kind_of(path: Path) -> AttachmentKind:
    return SUFFIX_KIND.get(path.suffix.lower(), "other")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_name(name: str) -> str:
    cleaned = "".join("_" if char in '<>:"/\\|?*' or ord(char) < 32 else char for char in name).strip(" .")
    return cleaned[:150] or "file"


def inspect_metadata(path: Path, kind: AttachmentKind) -> tuple[dict, str]:
    """Header-only metadata; never decodes full rasters or reads whole datasets."""
    try:
        if kind == "image":
            from PIL import Image

            with Image.open(path) as image:
                return ({"width": image.width, "height": image.height, "mode": image.mode,
                         "format": image.format}, f"{image.width}×{image.height} {image.mode}")
        if kind == "raster":
            import rasterio

            with rasterio.open(path) as dataset:
                crs = dataset.crs.to_string() if dataset.crs else None
                bounds = list(dataset.bounds) if dataset.crs else None
                metadata = {
                    "width": dataset.width, "height": dataset.height, "bands": dataset.count,
                    "dtypes": sorted(set(dataset.dtypes)), "crs": crs, "bounds": bounds,
                    "resolution": list(dataset.res), "nodata": dataset.nodata,
                    "overviews": dataset.overviews(1) if dataset.count else [],
                    "georeferenced": bool(dataset.crs),
                }
                label = "GeoTIFF" if crs else "TIFF"
                return metadata, (f"{label} {dataset.width}×{dataset.height}, {dataset.count} 波段"
                                  + (f", {crs}" if crs else ""))
        if kind == "pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            info = reader.metadata or {}
            metadata = {"pages": len(reader.pages), "title": info.get("/Title"),
                        "encrypted": reader.is_encrypted}
            return metadata, f"PDF {len(reader.pages)} 页"
        if kind in ("geojson", "shapefile", "vector"):
            import pyogrio

            info = pyogrio.read_info(str(path))
            fields = [str(item) for item in list(info.get("fields", []))[:80]]
            metadata = {
                "features": int(info.get("features", -1)), "geometry_type": info.get("geometry_type"),
                "crs": info.get("crs"), "fields": fields,
                "bounds": [float(value) for value in info["total_bounds"]] if info.get("total_bounds") is not None else None,
                "layer_count": len(pyogrio.list_layers(str(path))),
            }
            return metadata, f"{info.get('geometry_type') or '矢量'} · {metadata['features']} 要素"
        if kind in ("text", "table"):
            if path.suffix.lower() == ".docx":
                return {"format": "DOCX"}, "Word"
            if path.suffix.lower() == ".pptx":
                return {"format": "PPTX"}, "PowerPoint"
            if path.suffix.lower() == ".xls":
                import xlrd

                with xlrd.open_workbook(path, on_demand=True) as workbook:
                    sheets = workbook.sheet_names()
                return {"sheets": sheets}, f"Excel {len(sheets)} 个工作表"
            if path.suffix.lower() == ".xlsx":
                from openpyxl import load_workbook

                workbook = load_workbook(path, read_only=True)
                sheets = {sheet.title: sheet.max_row for sheet in workbook.worksheets}
                workbook.close()
                return {"sheets": sheets}, f"Excel {len(sheets)} 个工作表"
            with path.open("rb") as stream:
                head = stream.read(65536)
            lines = head.count(b"\n")
            text = head.decode("utf-8", errors="replace")
            first = text.splitlines()[0][:200] if text else ""
            return {"head_lines": lines, "first_line": first}, f"文本 {path.stat().st_size} 字节"
        if kind == "audio":
            return {}, "音频"
    except Exception as error:
        return {"inspection_error": type(error).__name__}, "无法读取文件头"
    return {}, ""


class Attachments:
    def __init__(self, workspace: Workspace, access=None):
        self.ws, self.access = workspace, access

    def _root(self) -> Path:
        return self.ws.require() / "attachments"

    def _save(self, view: AttachmentView) -> dict:
        data = view.model_dump(mode="json")
        self.ws.add("agent_attachment", data | {"name": view.name}, identifier=view.id)
        return data

    def list(self, conversation_id: str | None = None) -> list[dict]:
        rows = [row["data"] for row in self.ws.list("agent_attachment")]
        if conversation_id:
            rows = [row for row in rows if row.get("conversation_id") == conversation_id]
        return sorted(rows, key=lambda item: item["created_at"], reverse=True)

    def get(self, attachment_id: str) -> AttachmentView:
        record = self.ws.get("agent_attachment", attachment_id)
        return AttachmentView.model_validate(record["data"])

    def path(self, view: AttachmentView) -> Path:
        if view.storage == "copied" and view.path_rel:
            return inside(self.ws.require(), view.path_rel)
        if view.source_path:
            path = Path(view.source_path)
            if not path.is_file():
                raise UserError("原始文件已移动或删除", "attachment_missing", 404)
            return path
        raise UserError("附件文件不可用", "attachment_missing", 404)

    def register_paths(self, body: AttachmentRegister) -> list[dict]:
        if self.access is None:
            raise UserError("未授权的文件路径", "path_not_granted", 403)
        sources = [self.access.selected(item) for item in body.paths]
        handled: set[Path] = set()
        results = []
        for source in sources:
            if source in handled:
                continue
            if not source.is_file():
                raise UserError("文件不存在", "file_not_found", 404)
            if source.suffix.lower() in BLOCKED_SUFFIXES:
                raise UserError("不支持该类型的附件", "attachment_type_blocked", 415)
            members = [source]
            if source.suffix.lower() == ".shp":
                members += [companion for suffix in SHAPEFILE_COMPANIONS
                            if (companion := source.with_name(source.stem + suffix)).is_file()]
                if not source.with_name(source.stem + ".dbf").is_file() or not source.with_name(
                        source.stem + ".shx").is_file():
                    raise UserError("Shapefile 缺少 .shx 或 .dbf 配套文件", "shapefile_incomplete", 422)
            handled.update(members)
            results.append(self._ingest(source, members, body.conversation_id))
        return results

    def _ingest(self, source: Path, members: list[Path], conversation_id: str | None) -> dict:
        identifier = uid()
        kind = kind_of(source)
        total = sum(member.stat().st_size for member in members)
        name = source.name
        storage: Literal["copied", "referenced"] = "copied" if total <= COPY_LIMIT else "referenced"
        path_rel = None
        target = source
        if storage == "copied":
            directory = self._root() / identifier
            directory.mkdir(parents=True, exist_ok=False)
            for member in members:
                shutil.copy2(member, directory / member.name)
            target = directory / source.name
            path_rel = target.relative_to(self.ws.require()).as_posix()
        metadata, summary = inspect_metadata(target, kind)
        view = AttachmentView(
            id=identifier, name=name, kind=kind,
            media_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
            size_bytes=total, storage=storage, path_rel=path_rel,
            source_path=str(source), sha256=_digest(target) if storage == "copied" else None,
            members=[AttachmentMember(name=member.name, size_bytes=member.stat().st_size,
                                      role="primary" if member == source else "companion")
                     for member in members],
            metadata=metadata if storage == "copied" else metadata | {
                "source_mtime": source.stat().st_mtime},
            summary=summary, conversation_id=conversation_id, created_at=now(),
        )
        return self._save(view)

    def upload(self, body: AttachmentUpload) -> dict:
        name = _safe_name(body.name)
        if Path(name).suffix.lower() in BLOCKED_SUFFIXES:
            raise UserError("不支持该类型的附件", "attachment_type_blocked", 415)
        try:
            raw = base64.b64decode(body.data_base64, validate=True)
        except ValueError as error:
            raise UserError("附件内容无效", "attachment_invalid") from error
        if not raw or len(raw) > UPLOAD_LIMIT:
            raise UserError("附件超过 25 MB", "attachment_too_large", 413)
        identifier = uid()
        directory = self._root() / identifier
        directory.mkdir(parents=True, exist_ok=False)
        target = directory / name
        target.write_bytes(raw)
        kind = kind_of(target)
        metadata, summary = inspect_metadata(target, kind)
        view = AttachmentView(
            id=identifier, name=name, kind=kind,
            media_type=(body.media_type if body.media_type != "application/octet-stream" else None)
                       or mimetypes.guess_type(name)[0] or "application/octet-stream",
            size_bytes=len(raw), storage="copied",
            path_rel=target.relative_to(self.ws.require()).as_posix(),
            sha256=hashlib.sha256(raw).hexdigest(),
            members=[AttachmentMember(name=name, size_bytes=len(raw))], metadata=metadata,
            summary=summary, conversation_id=body.conversation_id, created_at=now(),
        )
        return self._save(view)

    def link_run(self, attachment_ids: list[str], run_id: str, conversation_id: str) -> list[dict]:
        linked = []
        for identifier in attachment_ids:
            view = self.get(identifier)
            data = view.model_dump(mode="json")
            data["run_ids"] = sorted(set(view.run_ids) | {run_id})
            data["conversation_id"] = view.conversation_id or conversation_id
            self.ws.update("agent_attachment", identifier, data | {"name": view.name})
            linked.append(data)
        return linked

    def thumbnail(self, attachment_id: str, max_side: int = 512) -> bytes:
        view = self.get(attachment_id)
        return render_preview(self.path(view), view.kind, max_side)


def render_preview(path: Path, kind: str, max_side: int) -> bytes:
    """Downscaled PNG for images and rasters; rasters are read through decimated windows."""
    from PIL import Image

    max_side = max(64, min(max_side, 2048))
    if kind == "image":
        with Image.open(path) as image:
            image = image.convert("RGBA" if image.mode in ("RGBA", "LA", "P") else "RGB")
            image.thumbnail((max_side, max_side))
            output = io.BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()
    if kind == "raster":
        import numpy as np
        import rasterio
        from rasterio.enums import Resampling

        with rasterio.open(path) as dataset:
            scale = max(dataset.width, dataset.height) / max_side
            width = max(1, int(dataset.width / max(scale, 1)))
            height = max(1, int(dataset.height / max(scale, 1)))
            bands = [1, 2, 3] if dataset.count >= 3 else [1]
            data = dataset.read(bands, out_shape=(len(bands), height, width),
                                resampling=Resampling.average, masked=True)
            array = np.ma.filled(data.astype("float64"), np.nan)
            low, high = np.nanpercentile(array, 2), np.nanpercentile(array, 98)
            scaled = np.clip((array - low) / max(high - low, 1e-9) * 255, 0, 255)
            scaled = np.nan_to_num(scaled).astype("uint8")
            image = Image.fromarray(np.moveaxis(scaled, 0, -1) if len(bands) == 3 else scaled[0])
            output = io.BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()
    raise UserError("该附件不支持图像预览", "preview_unavailable", 415)


def attachment_reference(view: dict) -> dict:
    """The lightweight descriptor sent to the model; content is fetched by tools on demand."""
    return {key: view.get(key) for key in ("id", "name", "kind", "size_bytes", "summary")} | {
        "members": [member["name"] for member in view.get("members", [])][:12],
    }


def attachment_tools(*, vision: bool) -> FunctionToolset:
    tools = FunctionToolset(max_retries=3)

    def service(ctx: RunContext) -> Attachments:
        ctx.deps.check_binding()
        return Attachments(ctx.deps.workspace)

    def load(ctx: RunContext, attachment_id: str) -> tuple[Attachments, AttachmentView]:
        store = service(ctx)
        try:
            return store, store.get(attachment_id)
        except UserError as error:
            raise ModelRetry(f"{error.title}: {attachment_id}") from error

    @tools.tool
    def list_attachments(ctx: RunContext, conversation_only: bool = True) -> list[dict]:
        """List files the user attached (lightweight metadata only)."""
        conversation_id = (ctx.deps.context or {}).get("conversation_id") if conversation_only else None
        return [attachment_reference(item) for item in service(ctx).list(conversation_id)][:50]

    @tools.tool
    def inspect_attachment(ctx: RunContext, attachment_id: str) -> dict:
        """Read an attachment's header metadata (size, CRS, bands, pages, fields) and its local
        path for native scripts. Does not read pixels or full contents."""
        store, view = load(ctx, attachment_id)
        data = view.model_dump(mode="json", exclude={"source_path"})
        try:
            data["local_path"] = str(store.path(view))
        except UserError as error:
            data["local_path_error"] = error.title
        return data

    @tools.tool
    def read_attachment_text(ctx: RunContext, attachment_id: str, page_start: int = 1,
                             page_end: int | None = None, offset: int = 0, limit: int = 12000) -> dict:
        """Read bounded text: PDF and PPTX slides (1-based, at most 10 per call), Word DOCX, Excel XLS/XLSX,
        or a byte window of a text/CSV file. Office offsets are characters or rows respectively.
        Use for the parts you need, not whole documents."""
        store, view = load(ctx, attachment_id)
        path = store.path(view)
        limit = max(256, min(limit, 32000))
        if path.suffix.lower() in (".docx", ".xlsx", ".xls"):
            from .attachment_readers import read_office_text

            return read_office_text(path, offset)
        if path.suffix.lower() == ".pptx":
            from .attachment_readers import read_powerpoint

            return read_powerpoint(path, page_start, page_end, limit)
        if view.kind == "pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            start = max(1, page_start)
            end = min(len(reader.pages), page_end or start, start + 9)
            pages = [{"page": number, "text": (reader.pages[number - 1].extract_text() or "")[:limit]}
                     for number in range(start, end + 1)]
            return {"pages": pages, "page_count": len(reader.pages),
                    "next_page": end + 1 if end < len(reader.pages) else None}
        if view.kind in ("text", "table", "geojson") and path.suffix.lower() != ".xlsx":
            with path.open("rb") as stream:
                stream.seek(max(offset, 0))
                raw = stream.read(limit)
            size = path.stat().st_size
            return {"text": raw.decode("utf-8", errors="replace"), "offset": offset,
                    "next_offset": offset + len(raw) if offset + len(raw) < size else None,
                    "size_bytes": size}
        raise ModelRetry("This attachment kind has no text form; use inspect_attachment or a domain tool.")

    @tools.tool
    def read_vector_attributes(ctx: RunContext, attachment_id: str, offset: int = 0,
                               limit: int = 50, layer: str | None = None) -> dict:
        """Read a page of attribute rows (no geometry coordinates) from GeoJSON/Shapefile/GPKG."""
        store, view = load(ctx, attachment_id)
        if view.kind not in ("geojson", "shapefile", "vector"):
            raise ModelRetry("Not a vector attachment.")
        import pyogrio

        frame = pyogrio.read_dataframe(str(store.path(view)), layer=layer, skip_features=max(offset, 0),
                                       max_features=max(1, min(limit, 200)), read_geometry=False)
        rows = frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
        return {"rows": [{key: (str(value)[:200] if value is not None else None)
                          for key, value in row.items()} for row in rows],
                "offset": offset, "returned": len(rows)}

    @tools.tool
    def view_attachment_image(ctx: RunContext, attachment_id: str, max_side: int = 2048,
                              page: int = 1):
        """Look at an image, raster preview or PDF page (1-based) with the vision model. Only for visual
        interpretation; numeric analysis must use domain tools."""
        store, view = load(ctx, attachment_id)
        if not vision:
            raise ModelRetry("The configured model has no vision input enabled; use metadata or "
                             "domain tools instead.")
        if view.kind not in ("image", "raster", "pdf"):
            raise ModelRetry("Not an image attachment.")
        try:
            if view.kind == "pdf":
                from .attachment_readers import pdf_page

                png = pdf_page(store.path(view), page, max_side)
            else:
                png = render_preview(store.path(view), view.kind, max_side)
        except UserError as error:
            raise ModelRetry(error.title) from error
        except (OSError, ValueError) as error:
            raise ModelRetry("无法读取该图片，文件可能损坏") from error
        # Keep binary input outside the tool result: Harness ToolOutputLimits serializes and
        # truncates oversized return values, destroying their multimodal content.
        return ToolReturn(
            return_value={"name": view.name, "max_side": max_side, "status": "image_loaded"},
            content=[f"{view.name} preview (downscaled)",
                     BinaryContent(data=png, media_type="image/png")],
        )

    return tools
