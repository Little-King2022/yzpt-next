"""Install an ONNX plot-segmentation model into the add-in model library.

    uv run --project backend python resources/tools/install_model.py MODEL.onnx \
        [--id ID] [--name NAME] [--source TEXT] [--dest DIR]

The default destination is the user library (``%APPDATA%/YZPT/models``). Use
``--dest resources/models`` to bundle a model with the app (stored through Git LFS).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import model_library
from app.core import UserError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", type=Path)
    parser.add_argument("--id")
    parser.add_argument("--name")
    parser.add_argument("--source")
    parser.add_argument("--dest", type=Path)
    args = parser.parse_args()
    if "YZPT_CONFIG" not in os.environ and os.name == "nt":
        os.environ["YZPT_CONFIG"] = str(Path(os.environ["APPDATA"]) / "YZPT")
    try:
        model = model_library.install(
            args.model.resolve(),
            source=args.source,
            name=args.name,
            model_id=args.id,
            destination=args.dest,
        )
    except UserError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"{model.id}  {model.name}  {model.sha256[:12]}")
    print(model.path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
