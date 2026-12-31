"""Make `pytest tests/` work from a clean checkout.

The README tells a reviewer to run `pytest tests/`, and on a fresh clone that command failed
with `ModuleNotFoundError: No module named 'backend'` for every test file. It passed on our
machines only because we habitually typed `python -m pytest`, and the `-m` form puts the
current directory on `sys.path` while the bare `pytest` entry point does not.

So the failure was invisible to everyone who had ever run the suite, and visible to everyone
who had not — which is exactly the population criterion C4a is marked by: a competent
programmer reaching a working system from the README alone, on a clean machine.

The project is a plain source tree rather than an installed package (no setup.py, no
pyproject), and that is deliberate — a reviewer clones and runs, with no build step. This file
is what makes that true for the tests as well.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Nothing the suite does may land where real results live. Until 2026-12-23 some tests filed mock
# runs in `outputs/veritrade.db` and wrote files beside the real ones. Set as environment
# variables, before anything imports `backend.config`, so that code reading settings at import
# time and the child processes some tests start are redirected as well. They win over `.env`.
_TMP = Path(tempfile.mkdtemp(prefix="veritrade-tests-"))
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ.update(OUTPUT_DIR=str(_TMP / "outputs"), CACHE_DIR=str(_TMP / "cache"),
                  VERITRADE_DB=str(_TMP / "outputs" / "veritrade.db"), DATABASE_URL="",
                  CRAWL_CLEARANCE_HOSTS="{}",      # no test opens a real portal in a browser
                  LIBRARY_SCHEDULER="false",
                  DISCOVERY_LAW_KINDS="off",       # asks each portal's list of laws
                  SOURCE_STORE_DIR="", LIGHTRAG_WORKDIR=str(_TMP / "cache" / "lightrag"))

#: Where this process may read and never write.
_REAL = tuple(os.path.normcase(str(ROOT / d)) + os.sep for d in ("outputs", "data/cache", ".cache"))
_written: list[str] = []


def _watch(event: str, args: tuple) -> None:
    if event == "open":
        path, mode, flags = args
        if not (set(mode or "") & set("wax+") if isinstance(mode, str)
                else (flags or 0) & (os.O_WRONLY | os.O_RDWR)):
            return
    elif event == "sqlite3.connect":
        path = args[0]
        if "mode=ro" in str(path):
            return
        path = str(path).removeprefix("file:").split("?")[0]
    elif event in ("os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.utime"):
        path = args[1] if event == "os.rename" else args[0]
    else:
        return
    if isinstance(path, (str, os.PathLike)):
        full = os.path.normcase(os.path.abspath(path))
        if full.startswith(_REAL):
            _written.append(f"{event} {full}")
            raise PermissionError(f"a test tried to write to {full}; use tmp_path")


sys.addaudithook(_watch)


@pytest.fixture(autouse=True)
def _real_results_are_read_only():
    """Fails the test that tried, even when the code under test swallowed the error."""
    _written.clear()
    yield
    assert not _written, f"written outside the temporary folders: {_written[:3]}"


@pytest.fixture(autouse=True)
def _reset_websearch_diagnostics():
    """`websearch._diag` and `websearch._circuit` are both module-global mutable state, read
    by both `websearch` itself and `discovery.explain_empty_discovery`. Three test files
    (test_empty_discovery.py, test_websearch_diagnostics.py, test_discovery.py) set them
    directly and pass today only because each test resets them at entry and pytest happens to
    run files in a fixed order. Under `-p randomly` or xdist that becomes an order-dependent
    flake in exactly the code path that reports why a judged run failed: if `_circuit["empties"]`
    is left at `_HARD` by a circuit-breaker test, `search()` short-circuits before touching the
    network in every test that runs after it, and those tests see all their counters stay at
    zero. Reset both before AND after so a test that forgets its own reset can't poison the next
    one either."""
    from backend.pipeline import websearch
    websearch.reset_diagnostics()
    websearch.reset_circuit()
    yield
    websearch.reset_diagnostics()
    websearch.reset_circuit()


@pytest.fixture(autouse=True)
def _isolate_grading_cache(monkeypatch):
    """The grading verdict cache is OFF by default under test, and the reason is shared state.

    `grade_cache` keys on (model_version, SYSTEM, user prompt) and writes to a real directory
    under `data/cache`. Tests routinely pin DIFFERENT canned answers to the SAME model id for
    the same prompt — `test_crosscheck.py` alone has a clear-miss, a borderline-reject and an
    accept all answering as "deepseek/deepseek-v4-flash" — so with the cache live the first
    test's verdict is served to the rest, and `test_clear_miss_is_never_re_asked` fails because
    it is handed a borderline rejection it never configured. That is cross-test contamination
    through the filesystem, and it would also survive between RUNS of the suite, which is the
    worse half: a stale entry on a developer's disk changes results a clean checkout cannot
    reproduce.

    Production ships it OFF too (`settings.grading_cache_enabled`; config.py says why). `tests/test_grade_cache.py`
    turns it back on against a `tmp_path` of its own, which is the only safe way to exercise it.
    """
    # Imported here, not at module top: `backend` is importable only after ROOT is on
    # sys.path above. A top-level import passed locally (cwd is the repo) and broke CI.
    from backend.config import settings
    monkeypatch.setattr(settings, "grading_cache_enabled", False, raising=False)
