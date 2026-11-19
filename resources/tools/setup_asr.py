"""Install the SenseVoice-Small (int8, sherpa-onnx) speech model for Agentic voice input.

Downloads the official sherpa-onnx release archive (or uses --archive), verifies SHA-256 and
extracts only the model and tokens into <config>/models/asr/sense-voice-small/. The model is not
committed to the repository; packaging copies it from the same location.

    uv run --project backend python resources/tools/setup_asr.py --config-directory "$env:APPDATA\\YZPT"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2"
SHA256 = "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63"
MEMBERS = {"model.int8.onnx", "tokens.txt"}


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            value.update(chunk)
    return value.hexdigest()


def default_config_directory() -> Path:
    if os.getenv("YZPT_CONFIG"):
        return Path(os.environ["YZPT_CONFIG"])
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "YZPT"
    if os.name == "nt":
        return Path(os.getenv("APPDATA", Path.home() / "AppData" / "Roaming")) / "YZPT"
    return Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "YZPT"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-directory", type=Path,
                        default=default_config_directory())
    parser.add_argument("--archive", type=Path, help="already downloaded release archive")
    args = parser.parse_args()
    target = args.config_directory / "models" / "asr" / "sense-voice-small"
    with tempfile.TemporaryDirectory() as temporary:
        archive = args.archive
        if archive is None:
            archive = Path(temporary) / (NAME + ".tar.bz2")
            print("downloading", URL)
            urllib.request.urlretrieve(URL, archive)
        actual = digest(archive)
        if actual != SHA256:
            raise SystemExit(f"SHA-256 mismatch: {actual}")
        staging = Path(temporary) / "staging"
        staging.mkdir()
        with tarfile.open(archive, "r:bz2") as bundle:
            for member in bundle.getmembers():
                name = Path(member.name).name
                if member.isfile() and name in MEMBERS and Path(member.name).parent.name == NAME:
                    with bundle.extractfile(member) as source, (staging / name).open("wb") as sink:
                        shutil.copyfileobj(source, sink)
        missing = MEMBERS - {item.name for item in staging.iterdir()}
        if missing:
            raise SystemExit(f"archive is missing {sorted(missing)}")
        manifest = {
            "id": "sense-voice-small", "name": "SenseVoice-Small", "runtime": "sherpa-onnx",
            "source": URL, "archive_sha256": SHA256, "languages": ["zh", "en", "ja", "ko", "yue"],
            "files": {name: digest(staging / name) for name in sorted(MEMBERS)},
        }
        (staging / "model.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, target)
    print("installed", target)


if __name__ == "__main__":
    main()
