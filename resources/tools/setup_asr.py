"""Install the SenseVoice-Small (int8, sherpa-onnx) speech model for Agentic voice input.

Downloads the official sherpa-onnx release archive (or uses --archive), verifies SHA-256 and
extracts only the model and tokens into <config>/models/asr/sense-voice-small/. The model is not
committed to the repository; packaging copies it from the same location.

    uv run --project backend python resources/tools/setup_asr.py --config-directory "$env:APPDATA\\YZPT"
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.asr_install import MODEL_ID, install_model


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
    target = args.config_directory / "models" / "asr" / MODEL_ID
    install_model(target, lambda *_: None, args.archive)
    print("installed", target)


if __name__ == "__main__":
    main()
