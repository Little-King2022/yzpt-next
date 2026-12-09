"""Repository guards: secrets, generated folders, and large binaries outside Git LFS."""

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


def lfs(relative: Path) -> bool:
    """Bundled models and example weights must be stored through Git LFS."""
    folder = relative.parts[:2]
    is_example_weight = folder == ("resources", "examples") and relative.suffix.lower() in {".onnx", ".pt"}
    if folder != ("resources", "models") and not is_example_weight:
        return False
    result = subprocess.run(
        ["git", "check-attr", "filter", "--", relative.as_posix()],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip().endswith(": filter: lfs")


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
        private_demo = relative.parts[:2] == ("resources", "demo")
        skipped = private_demo or any(part in SKIP for part in relative.parts)
        if skipped or not path.is_file():
            if staged and skipped:
                errors.append(f"Blocked generated/private path: {relative}")
            continue
        if path.suffix.lower() in BLOCKED or path.stat().st_size > 10 * 1024 * 1024:
            if not lfs(relative):
                errors.append(f"Blocked binary or large file: {relative}")
            continue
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
