# SPDX-License-Identifier: AGPL-3.0-only
"""Inventory installed dependencies and fail closed on unreviewed license families."""

from __future__ import annotations

import importlib.metadata as metadata
import json
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPROVED = {
    "MIT",
    "MIT-CMU",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "Apache-2.0",
    "ISC",
    "LGPL-2.1-or-later",
    "LGPL-3.0-or-later",
    "GPL-3.0-only",
    "AGPL-3.0-only",
    "0BSD",
    "Zlib",
    "CC0-1.0",
    "Python-2.0",
    "PSF-2.0",
    "MPL-2.0",
    "CC-BY-4.0",
    "BlueOak-1.0.0",
    "Unlicense",
    "HPND",
    "BSD",
    "MIT-0",
}
CLASSIFIERS = {
    "MIT License": "MIT",
    "BSD License": "BSD-3-Clause",
    "Apache Software License": "Apache-2.0",
    "ISC License (ISCL)": "ISC",
    "Python Software Foundation License": "PSF-2.0",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
}
REVIEWED = {
    "loguru": "MIT",
    "pyproj": "MIT",
    "pillow": "MIT-CMU",
    "et-xmlfile": "MIT",
    "protobuf": "BSD-3-Clause",
}


def allowed(expression: str) -> bool:
    parts = [
        part
        for part in re.split(r"[()\s]+", expression)
        if part and part not in {"AND", "OR"}
    ]
    return bool(parts) and all(part in APPROVED for part in parts)


def main() -> None:
    executable = shutil.which("pnpm.cmd") or shutil.which("pnpm")
    result = subprocess.run(
        [executable, "licenses", "list", "--json"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        encoding="utf-8",
    )
    npm = json.loads(result.stdout.lstrip("\ufeff"))
    inventory: list[dict] = []
    missing = []
    for license_name, packages in npm.items():
        for package in packages:
            inventory.append(
                {
                    "ecosystem": "npm",
                    "name": package["name"],
                    "version": ", ".join(package["versions"]),
                    "license": license_name,
                    "homepage": package.get("homepage", ""),
                }
            )
            if not allowed(license_name):
                missing.append(f"npm {package['name']}: {license_name}")
    for distribution in metadata.distributions():
        info = distribution.metadata
        name = info["Name"]
        expression = info.get("License-Expression", "")
        if not expression:
            for classifier in info.get_all("Classifier", []):
                candidate = CLASSIFIERS.get(classifier.rsplit(" :: ", 1)[-1])
                if candidate:
                    expression = candidate
                    break
        if not expression:
            legacy = info.get("License", "").strip()
            expression = {
                "MIT License": "MIT",
                "Apache 2.0": "Apache-2.0",
                "BSD-3-Clause": "BSD-3-Clause",
                "BSD": "BSD-3-Clause",
            }.get(legacy, legacy if allowed(legacy) else "")
        expression = expression or REVIEWED.get(name.lower(), "UNKNOWN")
        inventory.append(
            {
                "ecosystem": "pypi",
                "name": name,
                "version": distribution.version,
                "license": expression,
                "homepage": info.get("Home-page", ""),
            }
        )
        if not allowed(expression):
            missing.append(f"pypi {name}: {expression}")
    if missing:
        raise SystemExit("Unreviewed licenses:\n" + "\n".join(missing))
    for path in (ROOT / "backend/algorithms").glob("*/algorithm.yaml"):
        manifest = json.loads(path.read_text("utf-8"))
        if not allowed(manifest.get("license", {}).get("code", "")):
            raise SystemExit(f"Unreviewed algorithm license: {path.name}")
        for model in manifest.get("models", {}).get("bundled", []):
            if (
                not model.get("source")
                or not allowed(model.get("license", ""))
                or not re.fullmatch(r"[a-fA-F0-9]{64}", model.get("sha256", ""))
            ):
                raise SystemExit(f"Incomplete model provenance: {path.name}")
    inventory.sort(key=lambda item: (item["ecosystem"], item["name"].lower()))
    (ROOT / "resources/third-party.json").write_text(
        json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lines = [
        "# 第三方依赖声明",
        "",
        "由 `resources/tools/licenses.py` 根据已安装依赖生成。直接依赖在新增前核验 PyPI/npm 元数据；锁文件固定实际版本。各依赖保留原著作权与许可；随安装包分发的完整许可证文本在 M7 打包时收集。",
        "",
        "开发工具的额外许可：CC-BY-4.0（caniuse-lite 数据）、Python-2.0（argparse）、MPL-2.0（lightningcss）、BlueOak-1.0.0（minimatch）。它们不引入商业/非商用限制；数据与代码的原许可分别保留。",
        "",
        "| 生态 | 依赖 | 版本 | 许可 |",
        "|---|---|---|---|",
    ]
    lines.extend(
        f"| {item['ecosystem']} | {item['name']} | {item['version']} | {item['license']} |"
        for item in inventory
    )
    (ROOT / "THIRD_PARTY_NOTICES.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    print(f"License inventory: {len(inventory)} packages approved")


if __name__ == "__main__":
    main()
