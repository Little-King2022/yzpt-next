# SPDX-License-Identifier: AGPL-3.0-only
"""Generate a bounded synthetic GeoTIFF only for desktop integration tests."""

import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

path = Path(sys.argv[1])
x, y = np.meshgrid(np.arange(1024), np.arange(1024))
image = np.stack([(x % 256), (y % 256), ((x + y) % 256)]).astype(np.uint8)
with rasterio.open(
    path,
    "w",
    driver="GTiff",
    width=1024,
    height=1024,
    count=3,
    dtype="uint8",
    crs="EPSG:32650",
    transform=from_origin(500000, 3300000, 0.05, 0.05),
) as target:
    target.write(image)
