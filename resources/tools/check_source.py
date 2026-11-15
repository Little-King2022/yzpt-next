# SPDX-License-Identifier: AGPL-3.0-only
"""Repository guards for private development and eventual public release."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {
    "node_modules",
    ".venv",
    "out",
    "dist",
    "cache",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "artifacts",
    "test_projects",
    ".git",
}
SOURCE = {".py", ".ts", ".vue", ".mjs", ".css", ".html"}
SECRET = re.compile(
    r"(?:sk-proj-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"
)
BLOCKED = {
    ".dll",
    ".onnx",
    ".pt",
    ".pth",
    ".tif",
    ".tiff",
    ".db",
    ".las",
    ".laz",
    ".mxd",
    ".gpkg",
    ".shp",
    ".shx",
    ".dbf",
}


def check(staged: bool = False) -> list[str]:
    if staged:
        result = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        )
        paths = [
            ROOT / name for name in result.stdout.decode("utf-8").split("\0") if name
        ]
    else:
        paths = list(ROOT.rglob("*"))
    errors = []
    for path in paths:
        relative = path.relative_to(ROOT)
        if any(part in SKIP for part in relative.parts) or not path.is_file():
            if staged and any(part in SKIP for part in relative.parts):
                errors.append(f"Blocked generated/private path: {relative}")
            continue
        if path.suffix.lower() in BLOCKED or path.stat().st_size > 10 * 1024 * 1024:
            errors.append(f"Blocked binary or large file: {relative}")
            continue
        if path.suffix.lower() in SOURCE:
            text = path.read_text("utf-8-sig")
            if "SPDX-License-Identifier: AGPL-3.0-only" not in "\n".join(
                text.splitlines()[:8]
            ):
                errors.append(f"SPDX header missing: {relative}")
        try:
            text = path.read_text("utf-8-sig")
        except UnicodeDecodeError:
            continue
        if SECRET.search(text):
            errors.append(f"Possible secret: {relative}")
    return errors


if __name__ == "__main__":
    problems = check("--staged" in sys.argv)
    for problem in problems:
        print(problem)
    print(f"Source guard: {len(problems)} issue(s)")
    raise SystemExit(bool(problems))
