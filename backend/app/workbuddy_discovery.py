"""Per-profile loopback discovery for the development desktop's professional MCP endpoint."""

from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

import psutil
from loguru import logger

from .agent.credentials import _dpapi, write_local_file
from .core import UserError

ROOT = Path(__file__).resolve().parents[2]
DESCRIPTOR = "workbuddy-mcp.endpoint"


def desktop_profile() -> Path:
    if configured := os.environ.get("YZPT_USER_DATA"):
        return Path(configured).resolve()
    if os.name == "nt":
        return Path(os.environ["APPDATA"]) / "YZPT"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/YZPT"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "YZPT"


@dataclass(frozen=True)
class Endpoint:
    root: str
    desktop_pid: int
    desktop_created: float
    backend_pid: int
    backend_created: float
    port: int
    token: str = field(repr=False)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/v1/mcp/workbuddy/"


def process_alive(pid: int, created: float) -> bool:
    try:
        return psutil.Process(pid).create_time() == created
    except (psutil.Error, TypeError, ValueError):
        return False


def read_endpoint(profile: Path) -> Endpoint | None:
    try:
        raw = (profile / DESCRIPTOR).read_bytes()
        data = _dpapi(raw, False) if os.name == "nt" else raw
        endpoint = Endpoint(**json.loads(data))
        if (not isinstance(endpoint.port, int) or not 1 <= endpoint.port <= 65535
                or not isinstance(endpoint.token, str) or len(endpoint.token) != 64):
            return None
        return endpoint
    except (OSError, UserError, ValueError, TypeError):
        return None


@contextmanager
def advertise_endpoint(profile: Path, port: int):
    """Advertise only an Electron-owned backend. Unrelated API processes have no descriptor."""
    token = os.environ.get("YZPT_WORKBUDDY_TOKEN")
    desktop_pid = os.environ.get("YZPT_WORKBUDDY_DESKTOP_PID")
    if not token or not desktop_pid:
        yield
        return
    path = profile / DESCRIPTOR
    try:
        desktop = psutil.Process(int(desktop_pid))
        backend = psutil.Process()
        endpoint = Endpoint(str(ROOT), desktop.pid, desktop.create_time(), backend.pid,
                            backend.create_time(), port, token)
        data = json.dumps(asdict(endpoint)).encode()
        write_local_file(path, _dpapi(data, True) if os.name == "nt" else data)
    except (OSError, UserError, ValueError, psutil.Error):
        logger.warning("WorkBuddy MCP endpoint could not be published")
        yield
        return
    try:
        yield
    finally:
        if read_endpoint(profile) == endpoint:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("WorkBuddy MCP endpoint could not be removed")
