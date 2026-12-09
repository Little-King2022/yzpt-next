"""Compatibility entry point for existing stdio configurations."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("mcp_server.py")), run_name="__main__")
