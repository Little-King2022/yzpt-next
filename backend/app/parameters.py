# SPDX-License-Identifier: AGPL-3.0-only
from .core import merge_params


def layer_params(data: dict, kind: str) -> dict:
    keys = (
        (
            "crop",
            "variety_desc",
            "soil",
            "climate",
            "fertilization",
            "irrigation",
            "field_count",
            "plant_density",
            "plot_size",
        )
        if kind == "experiment"
        else ("flight",)
    )
    structured = {key: data[key] for key in keys if key in data and data[key] not in (None, "", {})}
    return merge_params((kind, structured), (kind, data.get("params_override", {})))["values"]
