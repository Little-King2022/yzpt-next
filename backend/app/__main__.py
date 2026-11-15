# SPDX-License-Identifier: AGPL-3.0-only
import multiprocessing
import os
import socket
from pathlib import Path

import uvicorn
from loguru import logger

from .api import create_app


def main() -> None:
    # Bound GDAL's block cache in the long-lived API process; tile reads otherwise keep
    # up to 5% of physical memory resident. Job workers restore the GDAL default.
    os.environ.setdefault("GDAL_CACHEMAX", "384")
    os.environ["YZPT_API_GDAL_CACHE"] = os.environ["GDAL_CACHEMAX"]
    config_dir = Path(os.getenv("YZPT_CONFIG", Path.home() / ".yzpt"))
    (config_dir / "logs").mkdir(parents=True, exist_ok=True)
    logger.add(
        config_dir / "logs/backend-{time:YYYY-MM-DD}.log",
        rotation="1 day",
        retention="14 days",
        encoding="utf-8",
    )
    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    app.state.server = server
    # Bind once and pass the socket, avoiding a free-port lookup race.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    print(f"YZPT_READY_PORT={listener.getsockname()[1]}", flush=True)
    server.run(sockets=[listener])


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
