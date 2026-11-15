# SPDX-License-Identifier: AGPL-3.0-only
"""Inspect runtime requirements and private legacy inputs without modifying them."""

import json
import struct
from importlib import metadata
from pathlib import Path

import onnxruntime as ort
import rasterio

root = Path(__file__).resolve().parents[2]
dll = Path(ort.__file__).parent / "capi/onnxruntime_providers_cuda.dll"
data = dll.read_bytes()
pe = struct.unpack_from("<I", data, 0x3C)[0]
sections = struct.unpack_from("<H", data, pe + 6)[0]
optional_size = struct.unpack_from("<H", data, pe + 20)[0]
optional = pe + 24
directory = optional + (
    112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96
)
imports_rva = struct.unpack_from("<I", data, directory + 8)[0]


def offset(rva: int) -> int:
    for index in range(sections):
        section = optional + optional_size + index * 40
        virtual_size, address, size, raw = struct.unpack_from(
            "<IIII", data, section + 8
        )
        if address <= rva < address + max(virtual_size, size):
            return raw + rva - address
    raise ValueError(rva)


cursor = offset(imports_rva)
names = []
while any(data[cursor : cursor + 20]):
    pointer = offset(struct.unpack_from("<I", data, cursor + 12)[0])
    names.append(data[pointer : data.index(b"\0", pointer)].decode())
    cursor += 20
print(
    json.dumps(
        {
            "ort": ort.__version__,
            "dll_imports": names,
            "extras": metadata.metadata("onnxruntime-gpu").get_all("Requires-Dist"),
        },
        indent=2,
    )
)
records = []
for path in (root.parent / "CODE").rglob("*"):
    if path.suffix.lower() not in (".tif", ".tiff") or any(
        part in {".svn", "venv", ".venv"} for part in path.parts
    ):
        continue
    try:
        with rasterio.open(path) as source:
            records.append(
                {
                    "path": str(path),
                    "bytes": path.stat().st_size,
                    "width": source.width,
                    "height": source.height,
                    "count": source.count,
                    "crs": str(source.crs),
                    "dtype": source.dtypes[0],
                }
            )
    except rasterio.errors.RasterioError as error:
        print(path.name, type(error).__name__)
cache = root / "resources/cache"
cache.mkdir(parents=True, exist_ok=True)
(cache / "legacy-rasters.json").write_text(
    json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8"
)
print(
    json.dumps(
        sorted(records, key=lambda record: record["bytes"], reverse=True)[:12],
        indent=2,
        ensure_ascii=False,
    )
)
