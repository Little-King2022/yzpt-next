# SPDX-License-Identifier: AGPL-3.0-only
"""Inspect only the explicitly public administrative dictionaries, read-only."""

import sqlite3
import sys
from pathlib import Path

path = Path(sys.argv[1]).resolve()
with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as source:
    for table in ("dic_district", "dic_district_town"):
        print(table, source.execute(f"PRAGMA table_info({table})").fetchall())
        print(source.execute(f"SELECT * FROM {table} LIMIT 2").fetchall())
