# SPDX-License-Identifier: AGPL-3.0-only
"""Install the explicitly requested optional NVIDIA runtime outside the source environment."""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

PACKAGES = {
    "nvidia-cuda-runtime": "13.0.96",
    "nvidia-cuda-nvrtc": "13.0.88",
    "nvidia-cublas": "13.0.2.14",
    "nvidia-cufft": "12.0.0.61",
    "nvidia-curand": "10.4.0.35",
    "nvidia-cudnn-cu13": "9.14.0.64",
}


def main() -> None:
    target = Path(
        os.environ.get(
            "YZPT_CUDA_RUNTIME",
            Path(os.environ["LOCALAPPDATA"]) / "YZPT/runtime/cuda-13",
        )
    )
    inventory = []
    for name, version in PACKAGES.items():
        url = f"https://pypi.org/pypi/{name}/{version}/json"
        with urllib.request.urlopen(url) as response:
            metadata = json.load(response)
        wheels = [
            item
            for item in metadata["urls"]
            if item["filename"].endswith("win_amd64.whl")
        ]
        if len(wheels) != 1:
            raise RuntimeError(f"Expected exactly one official Windows wheel: {name}")
        inventory.append(
            {
                "name": name,
                "version": version,
                "source": url,
                "sha256": wheels[0]["digests"]["sha256"],
                "license": metadata["info"].get("license_expression")
                or metadata["info"].get("license")
                or "NVIDIA Software License Agreement; see installed license files",
            }
        )
    target.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            sys.executable,
            "--target",
            str(target),
            "--no-deps",
            *[f"{name}=={version}" for name, version in PACKAGES.items()],
        ],
        check=True,
    )
    (target / "runtime-manifest.json").write_text(
        json.dumps(inventory, indent=2), encoding="utf-8"
    )
    print(f"Optional NVIDIA runtime installed: {target}")


if __name__ == "__main__":
    main()
