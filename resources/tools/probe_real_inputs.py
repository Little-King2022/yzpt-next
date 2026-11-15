# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only input inspection and real-model CUDA session verification."""

import json
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.runtime import gpu_info, initialize_cuda

print(json.dumps(gpu_info(), indent=2, ensure_ascii=False))
initialize_cuda()
model = Path(sys.argv[1])
session = ort.InferenceSession(
    str(model), providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
)
print("providers", session.get_providers())
print("inputs", [(node.name, node.shape, node.type) for node in session.get_inputs()])
blob = np.zeros((1, 3, 960, 960), dtype=np.float32)
outputs = session.run(None, {session.get_inputs()[0].name: blob})
print("real_model_output_shapes", [output.shape for output in outputs])
records = []
for source_path in Path(sys.argv[2]).rglob("*.tif"):
    if "(1)" in source_path.stem:
        continue
    with rasterio.open(source_path) as source:
        records.append(
            {
                "path": str(source_path),
                "bytes": source_path.stat().st_size,
                "width": source.width,
                "height": source.height,
                "count": source.count,
                "dtype": source.dtypes[0],
                "crs": str(source.crs),
                "bounds": list(source.bounds),
            }
        )
target = Path(__file__).resolve().parents[2] / "resources/cache/real-inputs.json"
target.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
print(
    json.dumps(
        sorted(records, key=lambda row: row["bytes"], reverse=True)[:8],
        indent=2,
        ensure_ascii=False,
    )
)
