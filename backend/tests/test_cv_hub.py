"""ModelScope downloads and Hugging Face fallback through the public hub contract."""

from __future__ import annotations

import hashlib
import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import huggingface_hub
import pytest
from huggingface_hub.errors import GatedRepoError

from app.core import Settings, UserError
from app.cv import hub, modelscope

REPO = "facebook/example"
COMMIT = "a" * 40
FILES = {"config.json": b'{"model_type": "example"}', "model.safetensors": b"weight bytes"}


class Response(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200, headers: dict[str, str] | None = None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "模型 工坊")


@pytest.fixture
def mirror(monkeypatch):
    calls = []

    def open_request(request, *, timeout):
        assert timeout > 0
        assert request.get_header("Authorization") is None
        assert request.get_header("Cookie") is None
        url = urlparse(request.full_url)
        assert url.netloc == "modelscope.cn"
        route = url.path.removeprefix(f"/api/v1/models/{REPO}")
        query = parse_qs(url.query)
        byte_range = request.get_header("Range")
        calls.append((route, query, byte_range))
        if route == "/commits":
            assert query["Ref"] == ["master"]
            return Response(json.dumps({"Success": True, "Data": {"Commit": [{"Id": COMMIT}]}}).encode())
        assert query["Revision"] == [COMMIT]
        if route == "/repo/files":
            assert query["Recursive"] == ["true"]
            files = [{"Path": name, "Size": len(data), "Sha256": hashlib.sha256(data).hexdigest(),
                      "Revision": str(index + 1) * 40} for index, (name, data) in enumerate(FILES.items())]
            return Response(json.dumps({"Success": True, "Data": {"Files": files}}).encode())
        assert route == "/repo"
        data = FILES[query["FilePath"][0]]
        if byte_range:
            offset = int(byte_range.removeprefix("bytes=").removesuffix("-"))
            return Response(data[offset:], 206, {"Content-Range": f"bytes {offset}-{len(data) - 1}/{len(data)}"})
        return Response(data)

    monkeypatch.setattr(modelscope, "urlopen", open_request)
    return calls, open_request


def test_modelscope_resolves_snapshot_and_reuses_verified_cache(settings, mirror):
    calls, _ = mirror
    assert hub.hub_settings(settings).source == "auto"
    hub.update_hub_settings(settings, hub.HubSettingsUpdate(endpoint="https://hf.example/"))
    saved = hub.update_hub_settings(settings, hub.HubSettingsUpdate(source="modelscope"))
    assert saved.endpoint == "https://hf.example"
    assert hub.hub_settings(Settings(settings.directory)).source == "modelscope"

    config = hub.download(settings, REPO, "config.json")
    model = hub.download(settings, REPO, "model.safetensors", config.revision, source=config.source)
    assert model.source == config.source == "modelscope"
    assert model.revision == config.revision == COMMIT
    assert Path(config.path).parent == Path(model.path).parent == (
        hub.cache_directory(settings) / "modelscope" / REPO / "snapshots" / COMMIT
    )
    assert Path(model.path).read_bytes() == FILES[model.filename]
    assert model.sha256 == hashlib.sha256(FILES[model.filename]).hexdigest()
    assert hub.download(settings, REPO, model.filename, model.revision) == model
    assert [route for route, _, _ in calls].count("/commits") == 1
    assert [route for route, _, _ in calls].count("/repo") == 2


def test_cached_only_requires_complete_verified_files_and_never_transfers_weights(settings, mirror):
    calls, _ = mirror
    names = tuple(FILES)
    assert not list(hub.cached_model_revisions(settings, REPO, names, None, None))
    models = [hub.download(settings, REPO, name, COMMIT, source="modelscope") for name in names]
    assert list(hub.cached_model_revisions(settings, REPO, names, None, None)) == [("modelscope", COMMIT)]
    assert not list(hub.cached_model_revisions(settings, REPO, names, COMMIT, "huggingface"))
    calls.clear()
    for model in models:
        assert hub.download(settings, REPO, model.filename, COMMIT, source="modelscope", cached_only=True) == model
    Path(models[1].path).write_bytes(b"x" * models[1].size_bytes)
    with pytest.raises(UserError) as error:
        hub.download(settings, REPO, models[1].filename, COMMIT, source="modelscope", cached_only=True)
    assert error.value.code == "hub_download_required"
    assert all(route == "/repo/files" for route, _, _ in calls)


@pytest.mark.parametrize("range_status", [200, 206, None])
def test_modelscope_cancel_then_resume(settings, mirror, monkeypatch, range_status):
    calls, transport = mirror
    cancel = threading.Event()
    filename = "model.safetensors"
    data = FILES[filename]

    class CancelAfterChunk(Response):
        def read1(self, size=-1):
            cancel.set()
            return self.read(4)

    def interrupt(request, *, timeout):
        if urlparse(request.full_url).path.endswith("/repo"):
            return CancelAfterChunk(data)
        return transport(request, timeout=timeout)

    monkeypatch.setattr(modelscope, "urlopen", interrupt)
    with pytest.raises(UserError) as stopped:
        hub.download(settings, REPO, filename, source="modelscope", cancel=cancel)
    assert stopped.value.code == "cancelled"
    cache = hub.cache_directory(settings)
    (partial,) = cache.rglob("*.part")
    assert partial.read_bytes() == data[:4]
    assert not list(cache.rglob(filename))

    def resume(request, *, timeout):
        response = transport(request, timeout=timeout)
        if request.get_header("Range") and range_status is None:
            response.close()
            return Response(data)
        if request.get_header("Range"):
            response.status = range_status
        return response

    monkeypatch.setattr(modelscope, "urlopen", resume)
    progress = []
    cancel.clear()
    result = hub.download(settings, REPO, filename, COMMIT, lambda value, _: progress.append(value),
                          source="modelscope", cancel=cancel)
    assert calls[-1][2] == "bytes=4-"
    assert progress[0] == pytest.approx(0 if range_status is None else 4 / len(data) * 0.99)
    assert progress[-1] == 1
    assert Path(result.path).read_bytes() == data
    assert not partial.exists()


def test_modelscope_hash_mismatch_does_not_publish_file(settings, mirror, monkeypatch):
    _, transport = mirror
    filename = "config.json"

    def corrupt(request, *, timeout):
        if urlparse(request.full_url).path.endswith("/repo"):
            return Response(b"x" * len(FILES[filename]))
        return transport(request, timeout=timeout)

    monkeypatch.setattr(modelscope, "urlopen", corrupt)
    with pytest.raises(UserError, match="SHA-256") as invalid:
        hub.download(settings, REPO, filename, source="modelscope")
    assert invalid.value.code == "hub_hash_mismatch"
    assert not list(hub.cache_directory(settings).rglob(filename))
    assert not list(hub.cache_directory(settings).rglob("*.part"))


@pytest.mark.parametrize("failure_kind", ["gated", "offline", "401", "403"])
def test_auto_falls_back_to_modelscope(settings, mirror, monkeypatch, failure_kind):
    calls, _ = mirror
    attempts = []

    def model_info(*args, **kwargs):
        attempts.append((args, kwargs))
        if failure_kind == "offline":
            raise httpx.ConnectError("offline")
        request = httpx.Request("GET", "https://huggingface.co")
        if failure_kind == "gated":
            raise GatedRepoError("gated", response=httpx.Response(403, request=request))
        raise httpx.HTTPStatusError("no access", request=request, response=httpx.Response(int(failure_kind)))

    monkeypatch.setattr(hub, "_api", lambda _: SimpleNamespace(model_info=model_info))
    result = hub.download(settings, REPO, "config.json", COMMIT)
    assert result.source == "modelscope"
    assert attempts == [((REPO,), {"revision": COMMIT, "files_metadata": True})]
    assert calls[0][0] == "/repo/files"

    with pytest.raises(UserError, match="Hugging Face") as absent:
        hub.download(settings, REPO, "missing.json", COMMIT)
    assert absent.value.code == "hub_not_found"
    assert "ModelScope" in str(absent.value)

    calls.clear()
    with pytest.raises(UserError, match="Hugging Face"):
        hub.download(settings, REPO, "config.json", source="huggingface")
    assert not calls


def test_auto_retains_huggingface_when_available(settings, mirror, monkeypatch):
    calls, _ = mirror
    filename = "model.safetensors"
    payload = FILES[filename]
    path = hub.cache_directory(settings) / filename
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    entry = SimpleNamespace(rfilename=filename, lfs={"sha256": hashlib.sha256(payload).hexdigest()})
    info = SimpleNamespace(sha=COMMIT, siblings=[entry])
    monkeypatch.setattr(hub, "_api", lambda _: SimpleNamespace(model_info=lambda *args, **kwargs: info))

    def download(repo_id, name, *, revision, **kwargs):
        assert (repo_id, name, revision) == (REPO, filename, COMMIT)
        return str(path)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    result = hub.download(settings, REPO, filename)
    assert result.source == "huggingface"
    assert result.path == str(path)
    assert not calls
