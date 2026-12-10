import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# keep test instances away from a running IDE
os.environ.setdefault("CHECK_PORT", "5112")
os.environ.setdefault("BROWSER_CHECK", "false")


@pytest.fixture
def app_copy(tmp_path):
    dst = tmp_path / "app"
    shutil.copytree(ROOT / "taskapp", dst, ignore=shutil.ignore_patterns("__pycache__"))
    return dst
