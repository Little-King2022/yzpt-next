from __future__ import annotations

from functools import lru_cache

from pyproj.database import query_crs_info

from ..core import UserError


@lru_cache(maxsize=1)
def catalog():
    return query_crs_info(auth_name="EPSG", allow_deprecated=False)


def search(q: str = "", near: str | None = None) -> list[dict]:
    recommended = set()
    common = {"4326", "4490", "3857"}
    if near:
        try:
            lon, lat = map(float, near.split(","))
            if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError()
        except ValueError as error:
            raise UserError("中心坐标无效", "invalid_coordinates") from error
        zone = min(60, max(1, int((lon + 180) // 6) + 1))
        recommended.add(str((32600 if lat >= 0 else 32700) + zone))
        meridian = round(lon / 3) * 3
        recommended.update(
            info.code
            for info in catalog()
            if info.name == f"CGCS2000 / 3-degree Gauss-Kruger CM {meridian}E"
        )
    result = []
    query = q.lower().removeprefix("epsg:")
    for info in catalog():
        if (not query and info.code in common | recommended) or (
            query and (query in info.name.lower() or query in info.code)
        ):
            result.append(
                {
                    "code": f"EPSG:{info.code}",
                    "name": info.name,
                    "kind": info.type.name.lower(),
                    "recommended": info.code in recommended,
                }
            )
    return sorted(result, key=lambda item: (not item["recommended"], item["code"]))[:100]
