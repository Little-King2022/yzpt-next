from __future__ import annotations

VERSION = "1.0.0"

ALGORITHMS = {
    "plant_height": {"name": "小区株高（P95）", "required_bands": [], "unit": "m",
                     "formula": "P95(DSM − ground) · 裸土 DTM 或本航次过道地面拟合"},
    "coverage": {"name": "植被覆盖度", "required_bands": ["red", "green", "blue"],
                 "unit": "%", "formula": "100 × count(normalized ExG > threshold) / valid RGB pixels"},
    "exg": {"name": "超绿指数 ExG", "required_bands": ["red", "green", "blue"],
            "unit": "1", "formula": "(2G − R − B) / (R + G + B); all valid RGB pixels"},
    "vari": {"name": "可见光抗大气指数 VARI", "required_bands": ["red", "green", "blue"],
             "unit": "1", "formula": "(G − R) / (G + R − B)"},
    "ndvi": {"name": "归一化植被指数 NDVI", "required_bands": ["nir", "red"],
             "unit": "1", "formula": "(NIR − R) / (NIR + R)"},
    "gndvi": {"name": "绿波段植被指数 GNDVI", "required_bands": ["nir", "green"],
              "unit": "1", "formula": "(NIR − G) / (NIR + G)"},
    "ndre": {"name": "红边归一化指数 NDRE", "required_bands": ["nir", "rededge"],
             "unit": "1", "formula": "(NIR − RedEdge) / (NIR + RedEdge)"},
    "zonal_stats": {"name": "栅格分区统计", "required_bands": [], "unit": "source",
                    "formula": "mean / min / max / population std of valid band pixels"},
    "panicle_count": {"name": "穗数模型检测", "required_bands": ["red", "green", "blue"],
                      "unit": "穗", "formula": "ONNX spike detections; polygon-center filtering + cross-tile NMS; agricultural accuracy unverified"},
    "band_math": {"name": "波段运算", "required_bands": [], "unit": "custom",
                  "formula": "User expression over b1...b256; bounded AST arithmetic; invalid or non-finite pixels remain missing"},
}


def catalog() -> list[dict]:
    return [dict(id=key, version=VERSION, available=True, **value)
            for key, value in ALGORITHMS.items()]
