# SPDX-License-Identifier: AGPL-3.0-only
"""Export only the administrative code/name dictionaries from the read-only legacy DB."""

import json
import re
import sqlite3
import sys
from pathlib import Path

source_path = Path(sys.argv[1]).resolve()
records = {}
with sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True) as source:
    for table in ("dic_district", "dic_district_town"):
        for code, name in source.execute(f"SELECT f_code, f_name FROM {table}"):
            if re.fullmatch(r"\d{6}", code or "") and name:
                records[code] = name
target = Path(__file__).resolve().parents[1] / "seed/districts.json"
target.write_text(
    json.dumps(
        [{"code": code, "name": records[code]} for code in sorted(records)],
        ensure_ascii=False,
        indent=2,
    )
    + "\n",
    encoding="utf-8",
)
print(
    f"Exported {len(records)} administrative code/name entries; no coordinates or URLs"
)
