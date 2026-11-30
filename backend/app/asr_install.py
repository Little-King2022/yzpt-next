"""Download and verify the pinned sherpa-onnx SenseVoice release before publishing its files."""

import hashlib
import json
import shutil
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.request import urlopen

MODEL_ID = "sense-voice-small"
NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2"
SHA256 = "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63"
FILES = ("model.int8.onnx", "tokens.txt")


def install_model(target: Path, progress: Callable[[int, int, bool], None], archive: Path | None = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".sensevoice-") as tmp:
        staging = Path(tmp)
        if archive is None:
            archive = staging / "release.tar.bz2"
            with urlopen(URL, timeout=45) as response, archive.open("wb") as output:
                total = int(response.headers.get("Content-Length") or 0)
                received = 0
                while chunk := response.read(1 << 20):
                    output.write(chunk)
                    received += len(chunk)
                    progress(received, total, False)
        length = archive.stat().st_size
        progress(length, length, True)
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
                raise ValueError("语音模型校验失败")
        files = staging / MODEL_ID
        files.mkdir()
        hashes: dict[str, str] = {}
        with tarfile.open(archive, "r|bz2") as bundle:
            for member in bundle:
                name = member.name.removeprefix("./").removeprefix(f"{NAME}/")
                if not member.isfile() or name not in FILES:
                    continue
                with bundle.extractfile(member) as source, (files / name).open("wb") as output:
                    shutil.copyfileobj(source, output, 1 << 20)
                with (files / name).open("rb") as stream:
                    hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        if set(hashes) != set(FILES):
            raise ValueError("语音模型文件不完整")
        manifest = {"id": MODEL_ID, "name": "SenseVoice-Small", "runtime": "sherpa-onnx",
                    "source": URL, "archive_sha256": SHA256, "languages": ["zh", "en", "ja", "ko", "yue"],
                    "files": hashes}
        (files / "model.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if not target.exists():
            files.replace(target)
        else:
            # Repair an incomplete installation, publishing any missing component last.
            for name in ["model.json", *sorted(FILES, key=lambda name: not (target / name).is_file())]:
                (files / name).replace(target / name)
