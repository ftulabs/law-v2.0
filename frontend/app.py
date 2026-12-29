"""VeriTrade dashboard (Streamlit): the shell.

This file does four things and nothing else: prepare the process, find out who is signed in,
register the sections of that person's role, and draw the header around the one they opened.
Each section is its own module:

    administrator   overview · home (Run) · results · compare · library · decisions ·
                    enginebench · accounts
    researcher      researcher (arrival) · results

`nav.py` owns the list of sections, `runner.py` the analyses, `shell.py` and `theme.py` the look.
Same backend the CLI and the API use. Run:  streamlit run frontend/app.py
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import streamlit as st

# Streamlit's source watcher walks every imported module's `__path__` to decide what to
# watch. `transformers` resolves that attribute through a LAZY importer, so the walk actually
# imports submodules — and some of them need `torchvision`, which we do not install. Every miss
# is caught by the watcher and logged as a full traceback: one session produced 368 of them
# plus 808 "[transformers] Accessing __path__" lines, 9,344 lines of log for an app that was
# working perfectly. Nothing was broken; it just looked broken, which during a 30-minute
# install is the same thing.
#
# Silencing that ONE logger is the whole fix. The first attempt was
# `fileWatcherType = "none"` in config.toml, which was worse than the problem: with the
# watcher off Streamlit also stops reloading changed modules, so a long-running server keeps
# serving stale code and reports it as `AttributeError: module has no attribute …` on a
# function that plainly exists. Hot reload stays on.
logging.getLogger("streamlit.watcher.local_sources_watcher").setLevel(logging.ERROR)

# allow `import backend...` when launched via `streamlit run frontend/app.py`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.console import enable_utf8_stdio  # noqa: E402

# The CLI entry points have done this since Round 1; the DASHBOARD never did, which is why a
# Mongolian pillar-6 run died in the browser and not in a terminal. Windows gives a process the
# console's ANSI code page (cp1252 here), so one Mongolian character in a `print` raised
# UnicodeEncodeError — inside the `except` block written so a dead query would not be fatal.
# The recovery path became the fatal path.
enable_utf8_stdio()

from backend import auth  # noqa: E402
from backend.storage import db  # noqa: E402
from frontend import (  # noqa: E402
    accounts, auth_ui, compare, decisions, enginebench, home, library, nav, overview, researcher,
    results, runner, shell, theme,
)

# Load the retrieval models on a background thread as soon as the server process starts, so
# the first run after a restart or deploy does not spend ~34 s importing and loading them.
from backend.pipeline import retrieval as _retrieval  # noqa: E402
_retrieval.start_preload()

from backend.corpus import refresh as _library_check  # noqa: E402

db.init_db()  # ensure schema exists on fresh mounts (no-op if tables already present)
_library_check.start_scheduler(busy=runner.any_running)     # does nothing until it is turned on
for _doc in ("whitepaper.html", "landing.html", "fonts.html", "redesign-2026-12.html"):
    shell.sync_static(_doc)

theme.page_config("VeriTrade")
theme.keyboard_guard()
theme.inject_css()          # tokens + typography + native-widget palette (both themes)

# Renders the landing page and stops here when nobody is signed in. The role is read from the
# account record on every rerun, never from a widget.
USER = auth_ui.require_user()
IS_ADMIN = auth.can_run(USER)
shell.inject()

_RENDER = {"overview": overview.render, "run": home.render, "results": results.render,
           "compare": compare.render, "library": library.render, "decisions": decisions.render,
           "engines": enginebench.render, "accounts": accounts.render,
           "arrive": researcher.render}


def _screen(key: str):
    def draw() -> None:
        if key == "results":
            results.read_address()
            title = results.title(USER)
        else:
            title = "" if key == "arrive" else nav.sections(USER.role)[key][0]
        shell.header(title, USER, brand=not IS_ADMIN)
        _RENDER[key](USER)
    draw.__name__ = f"screen_{key}"
    return draw


if IS_ADMIN:
    _logo = theme.logo_path()
    if _logo:
        st.logo(str(_logo), size="large")
_page = nav.build(USER.role, {k: _screen(k) for k in nav.sections(USER.role)})
if IS_ADMIN and runner.current(USER.user_id):
    with st.sidebar:
        runner.menu_line(USER.user_id)
_page.run()
theme.site_footer()     # every screen ends with the footer, not mid-content
