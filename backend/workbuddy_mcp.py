"""Absolute-path entry point usable from any MCP client's working directory."""

import argparse
import sys
from pathlib import Path

if __name__ == "__main__":
    # WorkBuddy invokes the managed Python with -I, independently of cwd and PYTHONPATH.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if sys.argv[1:2] == ["--launch-desktop"]:
        from app.workbuddy_bridge import run_desktop

        parser = argparse.ArgumentParser()
        parser.add_argument("--launch-desktop", nargs=2, required=True)
        args = parser.parse_args()
        profile, node = args.launch_desktop
        run_desktop(Path(profile).resolve(), node)
    else:
        from app.workbuddy_bridge import main

        main()
