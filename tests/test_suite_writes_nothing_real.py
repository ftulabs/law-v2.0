"""The suite may read `outputs/` and `data/cache/`, never write there (see conftest.py)."""
import sqlite3
import subprocess
import sys

import pytest

import conftest
from backend.config import ROOT, settings
from backend.storage import engine


def test_every_place_the_app_writes_is_temporary():
    for p in (settings.output_path, settings.cache_path, settings.db_path,
              settings.source_store_path):
        assert ROOT not in p.resolve().parents
    assert str(ROOT / "outputs") not in str(engine.get_engine().url)


def test_a_child_process_is_redirected_too():
    out = subprocess.run([sys.executable, "-c", "from backend.config import settings; "
                          "print(settings.output_path); print(settings.sqlalchemy_url)"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert out.count("veritrade-tests-") == 2


def test_a_write_to_the_real_folders_is_stopped():
    target = ROOT / "outputs" / "never_written.txt"
    with pytest.raises(PermissionError):
        target.write_text("x")
    with pytest.raises(PermissionError):
        sqlite3.connect(ROOT / "outputs" / "never_written.db")
    assert len(conftest._written) == 2 and not target.exists()
    conftest._written.clear()
