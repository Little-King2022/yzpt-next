# SPDX-License-Identifier: AGPL-3.0-only
"""Read the local design reference without copying private source material into the repo."""

import sys
from pathlib import Path

from pypdf import PdfReader

source = Path(sys.argv[1])
for index, page in enumerate(PdfReader(source).pages):
    print(f"PAGE {index + 1}\n{page.extract_text()}")
