# SPDX-License-Identifier: AGPL-3.0-only
import json
from pathlib import Path

from .api import create_app
from .core import Settings

if __name__ == "__main__":
    target = Path(__file__).parents[2] / "resources/openapi.json"
    api = create_app(settings=Settings(Path(__file__).parents[2] / "resources/cache/schema"))
    target.write_text(
        json.dumps(api.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
