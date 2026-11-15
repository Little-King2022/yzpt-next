# SPDX-License-Identifier: AGPL-3.0-only
"""Print runtime capabilities without paths, credentials or experiment data."""

import json
import platform

from .runtime import gpu_info

if __name__ == "__main__":
    print(
        json.dumps(
            {"python": platform.python_version(), "gpu": gpu_info()}, ensure_ascii=False, indent=2
        )
    )
