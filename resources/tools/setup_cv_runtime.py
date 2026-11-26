"""Install the optional cv-train runtime (D-71) from the locked spec, outside the source environment.

The application installs it through a `cv` Job (`runtime_install`); this command does the same for
development machines: `uv run --project backend python resources/tools/setup_cv_runtime.py`.
Set YZPT_CV_RUNTIME to choose another location.
"""

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.cv import runtime  # noqa: E402


def main() -> None:
    logs = runtime.runtime_root() / "install-logs"
    record = runtime.install(lambda value, message: print(f"{value:.0%} {message}", flush=True),
                             threading.Event(), logs)
    probe = record["probe"]
    print(f"torch {probe['torch']} · CUDA {probe['cuda_available']} · ultralytics {probe['ultralytics']}")


if __name__ == "__main__":
    main()
