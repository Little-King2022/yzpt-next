"""Hugging Face catalogue and pinned model downloads (D-73/D-78).

Only bounded summaries reach the model. Downloads pin a commit revision and verify the LFS
SHA-256. The token is read from the local credential store inside the service process and is
never written to Job parameters, logs, tool results or runner environments.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Callable, Iterator, Literal, Protocol

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from ..core import Settings, UserError

TOKEN_REFERENCE = "huggingface:token"
DEFAULT_ENDPOINT = "https://huggingface.co"
HubSource = Literal["huggingface", "modelscope"]
HubSourcePolicy = Literal["huggingface", "modelscope", "auto"]
HUB_TASKS = {
    "object_detection": "object-detection",
    "instance_segmentation": "image-segmentation",
    "semantic_segmentation": "image-segmentation",
    "image_classification": "image-classification",
    "feature_extraction": "image-feature-extraction",
    "mask_generation": "mask-generation",
}


class HubSettings(BaseModel):
    endpoint: str = DEFAULT_ENDPOINT
    token_configured: bool = False
    source: HubSourcePolicy = "auto"


class HubSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str | None = Field(default=None, pattern=r"^https://[A-Za-z0-9.-]+(:\d+)?/?$")
    token: str | None = Field(default=None, min_length=8, max_length=400)
    clear_token: bool = False
    source: HubSourcePolicy | None = None


class HubModelSummary(BaseModel):
    id: str
    task: str | None = None
    library: str | None = None
    downloads: int | None = None
    likes: int | None = None
    license: str | None = None
    gated: bool | str | None = None
    parameters: int | None = None
    base_models: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    url: str


class HubDatasetSummary(BaseModel):
    id: str
    downloads: int | None = None
    likes: int | None = None
    license: str | None = None
    gated: bool | str | None = None
    tasks: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    url: str


class HubFile(BaseModel):
    repo_id: str
    filename: str
    revision: str
    sha256: str
    size_bytes: int
    path: str
    source: HubSource = "huggingface"


class CancelSignal(Protocol):
    def is_set(self) -> bool: ...


def check_cancel(cancel: CancelSignal | None) -> None:
    if cancel is not None and cancel.is_set():
        raise UserError("已取消", "cancelled")


def file_sha256(path: Path, cancel: CancelSignal | None) -> str:
    if cancel is None:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            check_cancel(cancel)
            digest.update(chunk)
    return digest.hexdigest()


def hub_settings(settings: Settings) -> HubSettings:
    from ..agent.credentials import read_credential

    stored = settings.read().get("cv_hub") or {}
    return HubSettings(endpoint=stored.get("endpoint") or DEFAULT_ENDPOINT,
                       source=stored.get("source", "auto"),
                       token_configured=bool(read_credential(settings, TOKEN_REFERENCE)))


def update_hub_settings(settings: Settings, body: HubSettingsUpdate) -> HubSettings:
    from ..agent.credentials import delete_credential, write_credential

    updates = body.model_dump(include={"endpoint", "source"}, exclude_none=True)
    if body.endpoint is not None:
        updates["endpoint"] = body.endpoint.rstrip("/")
    if updates:
        with settings.lock:
            settings.write({"cv_hub": (settings.read().get("cv_hub") or {}) | updates})
    if body.clear_token:
        delete_credential(settings, TOKEN_REFERENCE)
    elif body.token:
        write_credential(settings, TOKEN_REFERENCE, body.token.strip())
    return hub_settings(settings)


def _api(settings: Settings):
    from huggingface_hub import HfApi

    from ..agent.credentials import read_credential

    return HfApi(endpoint=hub_settings(settings).endpoint,
                 token=read_credential(settings, TOKEN_REFERENCE) or False)


def _license(info) -> str | None:
    card = getattr(info, "card_data", None) or getattr(info, "cardData", None)
    value = None
    if card is not None:
        value = card.get("license") if isinstance(card, dict) else getattr(card, "license", None)
    if value is None:
        value = next((tag.split(":", 1)[1] for tag in (info.tags or []) if tag.startswith("license:")), None)
    return str(value) if value else None


def _date(value) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else (str(value) if value else None)


def _hub_error(error: Exception, *, dataset: bool = False) -> UserError:
    logger.warning("Hugging Face request failed: {}", type(error).__name__)
    name = type(error).__name__
    status = getattr(getattr(error, "response", None), "status_code", None)
    if name == "GatedRepoError" or status in {401, 403}:
        resource = "数据集" if dataset else "模型"
        return UserError(f"该{resource}需要在 Hugging Face 上获得访问授权", "hub_gated", 403)
    if status == 404 or name in {"RepositoryNotFoundError", "EntryNotFoundError", "RevisionNotFoundError"}:
        return UserError("Hugging Face 上没有找到该资源", "hub_not_found", 404)
    return UserError("无法访问 Hugging Face，请检查网络或镜像设置", "hub_unavailable", 502)


def search_models(settings: Settings, *, query: str | None = None, task: str | None = None,
                  library: str | None = None, author: str | None = None,
                  sort: Literal["downloads", "likes", "trending_score", "last_modified"] = "downloads",
                  limit: int = 20) -> list[HubModelSummary]:
    try:
        results = _api(settings).list_models(
            search=query or None, filter=[library] if library else None,
            pipeline_tag=HUB_TASKS.get(task, task) if task else None, author=author, sort=sort,
            limit=max(1, min(limit, 50)), expand=["downloads", "likes", "pipeline_tag", "library_name",
                                                 "gated", "lastModified", "tags", "cardData",
                                                 "safetensors"],
        )
        items = list(results)
    except Exception as error:
        raise _hub_error(error) from error
    endpoint = hub_settings(settings).endpoint
    summaries = []
    for info in items:
        tags = info.tags or []
        safetensors = getattr(info, "safetensors", None)
        summaries.append(HubModelSummary(
            id=info.id, task=info.pipeline_tag, library=info.library_name, downloads=info.downloads,
            likes=info.likes, license=_license(info), gated=getattr(info, "gated", None),
            parameters=getattr(safetensors, "total", None) if safetensors else None,
            base_models=[tag.split(":")[-1] for tag in tags if tag.startswith("base_model:")][:5],
            updated_at=_date(getattr(info, "last_modified", None)),
            url=f"{endpoint}/{info.id}",
        ))
    return summaries


def search_datasets(settings: Settings, *, query: str | None = None, task: str | None = None,
                    limit: int = 20) -> list[HubDatasetSummary]:
    try:
        items = list(_api(settings).list_datasets(
            search=query or None, task_categories=HUB_TASKS.get(task, task) if task else None,
            sort="downloads", limit=max(1, min(limit, 50)),
            expand=["downloads", "likes", "gated", "lastModified", "tags", "cardData"]))
    except Exception as error:
        raise _hub_error(error) from error
    endpoint = hub_settings(settings).endpoint
    return [HubDatasetSummary(
        id=info.id, downloads=info.downloads, likes=info.likes, license=_license(info),
        gated=getattr(info, "gated", None),
        tasks=[tag.split(":", 1)[1] for tag in (info.tags or []) if tag.startswith("task_categories:")],
        updated_at=_date(getattr(info, "last_modified", None)), url=f"{endpoint}/datasets/{info.id}",
    ) for info in items]


def model_card(settings: Settings, repo_id: str, max_chars: int = 6000) -> dict:
    try:
        api = _api(settings)
        info = api.model_info(repo_id, files_metadata=False)
        card = ""
        if any(item.rfilename == "README.md" for item in info.siblings or []):
            readme = Path(api.hf_hub_download(repo_id, "README.md", revision=info.sha,
                                              cache_dir=str(cache_directory(settings))))
            card = readme.read_text("utf-8", errors="replace")
            if card.startswith("---"):
                end = card.find(chr(10) + "---", 3)
                card = card[end + 4:].lstrip() if end > 0 else card
    except Exception as error:
        raise _hub_error(error) from error
    return {
        "id": info.id, "revision": info.sha, "task": info.pipeline_tag, "library": info.library_name,
        "license": _license(info), "gated": getattr(info, "gated", None),
        "files": [item.rfilename for item in (info.siblings or [])][:200],
        "card": card[:max_chars], "card_truncated": len(card) > max_chars,
    }


def cache_directory(settings: Settings) -> Path:
    return settings.directory / "cv" / "hub-cache"


def cached_model_revisions(settings: Settings, repo_id: str, filenames: tuple[str, ...],
                           revision: str | None, source: HubSource | None) -> Iterator[tuple[HubSource, str]]:
    from huggingface_hub.file_download import repo_folder_name

    from . import modelscope

    if revision is not None and not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        return
    policy = source or hub_settings(settings).source
    cache = cache_directory(settings)
    repositories: dict[HubSource, Path] = {
        "huggingface": cache / repo_folder_name(repo_id=repo_id, repo_type="model") / "snapshots",
        "modelscope": modelscope.snapshot_directory(cache, repo_id),
    }
    for provider, snapshots in repositories.items():
        if policy not in ("auto", provider):
            continue
        try:
            candidates = [snapshots / revision.lower()] if revision else sorted(
                (path for path in snapshots.iterdir() if re.fullmatch(r"[0-9a-f]{40}", path.name)),
                key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True,
            )
            for candidate in candidates:
                if all((candidate / name).is_file() for name in filenames):
                    yield provider, candidate.name
                    break
        except OSError:
            continue


def download_required() -> UserError:
    return UserError("模型底座缓存不完整，请确认下载", "hub_download_required", 409)


def dataset_info(settings: Settings, repo_id: str, revision: str):
    """Resolve a dataset ref and obtain the file identities at that revision."""
    try:
        info = _api(settings).dataset_info(repo_id, revision=revision, files_metadata=True)
    except Exception as error:
        raise _hub_error(error, dataset=True) from error
    if not re.fullmatch(r"[0-9a-f]{40}", info.sha or ""):
        raise UserError("Hugging Face 未返回可固定的提交版本", "hub_revision_missing", 409)
    if re.fullmatch(r"[0-9a-fA-F]{40}", revision) and info.sha != revision.lower():
        raise UserError("Hugging Face 返回的提交与请求版本不一致", "hub_revision_mismatch", 409)
    return info


def download_dataset_file(settings: Settings, info, entry, cancel: CancelSignal | None = None) -> HubFile:
    from huggingface_hub import hf_hub_download

    from ..agent.credentials import read_credential

    check_cancel(cancel)
    try:
        path = Path(hf_hub_download(
            info.id, entry.rfilename, repo_type="dataset", revision=info.sha,
            cache_dir=str(cache_directory(settings)), endpoint=hub_settings(settings).endpoint,
            token=read_credential(settings, TOKEN_REFERENCE) or False,
        ))
    except Exception as error:
        raise _hub_error(error, dataset=True) from error
    check_cancel(cancel)
    size = path.stat().st_size
    sha256 = hashlib.sha256()
    git = hashlib.sha1(f"blob {size}\0".encode(), usedforsecurity=False)
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            check_cancel(cancel)
            sha256.update(chunk)
            git.update(chunk)
    digest = sha256.hexdigest()
    expected = entry.lfs.get("sha256") if isinstance(entry.lfs, dict) else getattr(entry.lfs, "sha256", None)
    verified = digest == expected if expected else bool(entry.blob_id and git.hexdigest() == entry.blob_id)
    if not verified or (entry.size is not None and size != entry.size):
        raise UserError("Hugging Face 数据文件校验失败", "hub_hash_mismatch", 409)
    check_cancel(cancel)
    return HubFile(repo_id=info.id, filename=entry.rfilename, revision=info.sha,
                   sha256=digest, size_bytes=size, path=str(path))

def require_file_access(settings: Settings, repo_id: str, filename: str, revision: str) -> None:
    """Check a gated file with HEAD. This never transfers weight contents."""
    from huggingface_hub import get_hf_file_metadata, hf_hub_url

    api = _api(settings)
    url = hf_hub_url(repo_id, filename, revision=revision, endpoint=api.endpoint)
    try:
        get_hf_file_metadata(url, token=api.token, timeout=15)
    except Exception as error:
        if getattr(getattr(error, "response", None), "status_code", None) in {401, 403}:
            raise UserError(f"Hugging Face 未授权访问 {repo_id}，请申请访问并配置令牌",
                            "hub_gated", 403) from error
        raise _hub_error(error) from error


def download(settings: Settings, repo_id: str, filename: str, revision: str | None = None,
             progress: Callable[[float, str], None] = lambda *_: None, *,
             cancel: CancelSignal | None = None, source: HubSource | None = None,
             cached_only: bool = False) -> HubFile:
    """Download a pinned file. Pass the returned source with its commit for companion files."""
    from . import modelscope

    check_cancel(cancel)
    policy = source or hub_settings(settings).source
    cache_only = {"cached_only": True} if cached_only else {}
    hf_failure = None
    if policy != "modelscope":
        try:
            return _download_hf(settings, repo_id, filename, revision, progress, cancel, **cache_only)
        except UserError:
            raise
        except Exception as error:
            hf_failure = _hub_error(error)
            if policy == "huggingface" or not _can_fallback(error):
                raise hf_failure from None

    try:
        return modelscope.download(cache_directory(settings), repo_id, filename, revision, progress, cancel,
                                   **cache_only)
    except UserError as error:
        if hf_failure is not None and error.code == "hub_not_found":
            raise UserError(f"{hf_failure}，ModelScope 上也没有找到该模型文件或版本",
                            "hub_not_found", 404) from None
        raise


def _can_fallback(error: Exception) -> bool:
    import httpx
    from huggingface_hub.errors import GatedRepoError

    for failure in (error, error.__cause__):
        status = getattr(getattr(failure, "response", None), "status_code", None)
        if status in {401, 403} or (status is not None and status >= 500):
            return True
        if isinstance(failure, (GatedRepoError, httpx.TransportError, ConnectionError, TimeoutError)):
            return True
    return False


def _download_hf(settings: Settings, repo_id: str, filename: str, revision: str | None,
                 progress: Callable[[float, str], None], cancel: CancelSignal | None, *,
                 cached_only: bool = False) -> HubFile:
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    from ..agent.credentials import read_credential

    api = _api(settings)
    info = api.model_info(repo_id, revision=revision, files_metadata=True)
    pinned = info.sha
    if not pinned:
        raise UserError("Hugging Face 未提供模型的固定版本", "hub_metadata_invalid", 502)
    entry = next((item for item in info.siblings or [] if item.rfilename == filename), None)
    if entry is None:
        raise UserError("Hugging Face 仓库中没有该文件", "hub_not_found", 404)
    check_cancel(cancel)
    progress(0.1, f"下载 {filename}")
    try:
        path = Path(hf_hub_download(
            repo_id, filename, revision=pinned, cache_dir=str(cache_directory(settings)),
            token=read_credential(settings, TOKEN_REFERENCE) or False,
            endpoint=hub_settings(settings).endpoint, local_files_only=cached_only,
        ))
    except LocalEntryNotFoundError:
        if cached_only:
            raise download_required() from None
        raise
    check_cancel(cancel)
    digest = file_sha256(path, cancel)
    lfs = getattr(entry, "lfs", None)
    expected = (lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)) if lfs else None
    if expected and expected != digest:
        if cached_only:
            raise download_required()
        raise UserError("下载文件校验值不匹配", "hub_hash_mismatch", 409)
    check_cancel(cancel)
    progress(1.0, "下载完成")
    return HubFile(repo_id=repo_id, filename=filename, revision=pinned, sha256=digest,
                   size_bytes=path.stat().st_size, path=str(path), source="huggingface")
