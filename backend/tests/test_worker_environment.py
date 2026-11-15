import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.jobs import configure_worker_environment


@pytest.mark.parametrize("kind", ["import", "vector_import", "vector_export", "preprocess"])
def test_io_worker_cache_budget(monkeypatch, kind):
    monkeypatch.setenv("GDAL_CACHEMAX", "384")
    monkeypatch.setenv("YZPT_API_GDAL_CACHE", "384")
    monkeypatch.delenv("YZPT_JOB_GDAL_CACHE", raising=False)
    configure_worker_environment(kind, {"gdal_cache_mb": 768})
    assert os.environ["GDAL_CACHEMAX"] == "768"
    assert "YZPT_API_GDAL_CACHE" not in os.environ


def test_worker_uses_parent_runtime(monkeypatch):
    monkeypatch.setenv("GDAL_CACHEMAX", "384")
    monkeypatch.setenv("YZPT_API_GDAL_CACHE", "384")
    monkeypatch.setenv("YZPT_JOB_GDAL_CACHE", "256")
    configure_worker_environment("preprocess", {"gdal_cache_mb": 1024})
    assert os.environ["GDAL_CACHEMAX"] == "1024"


def test_io_budget_replaces_global_cache(monkeypatch):
    monkeypatch.setenv("GDAL_CACHEMAX", "4096")
    monkeypatch.delenv("YZPT_API_GDAL_CACHE", raising=False)
    monkeypatch.delenv("YZPT_JOB_GDAL_CACHE", raising=False)
    configure_worker_environment("import", {"gdal_cache_mb": 448})
    assert os.environ["GDAL_CACHEMAX"] == "448"


@pytest.mark.parametrize("global_cache,expected", [("384", None), ("777", "777")])
def test_auto_label_cache_behavior_is_unchanged(monkeypatch, global_cache, expected):
    monkeypatch.setenv("GDAL_CACHEMAX", global_cache)
    monkeypatch.setenv("YZPT_API_GDAL_CACHE", "384")
    monkeypatch.setenv("YZPT_JOB_GDAL_CACHE", "256")
    configure_worker_environment("auto_label")
    assert os.environ.get("GDAL_CACHEMAX") == expected


def test_cache_budget_before_gdal_initialization(tmp_path):
    script = tmp_path / "中文 worker cache probe.py"
    script.write_text(
        """import json
import sys
sys.path.insert(0, sys.argv[1])
from app.jobs import configure_worker_environment
configure_worker_environment("preprocess", {"gdal_cache_mb": 768})
import rasterio
from rasterio.env import get_gdal_config
with rasterio.Env():
    print(json.dumps({"cache_bytes": get_gdal_config("GDAL_CACHEMAX")}))
""",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment.update(GDAL_CACHEMAX="384", YZPT_API_GDAL_CACHE="384", PYTHONUTF8="1")
    environment.pop("YZPT_JOB_GDAL_CACHE", None)
    result = subprocess.run(
        [sys.executable, str(script), str(Path(__file__).parents[1])],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout)["cache_bytes"] == 768 * 1024**2
