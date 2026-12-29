"""Where a person can go: the sections of each role, and how to move between them.

Streamlit's own navigation is used rather than a row of buttons, so every section has a URL,
the browser's Back button works, and the current section is announced to a screen reader.

An administrator gets the left menu. A researcher has two screens, one after the other
(choose, then read), so they get no menu: a menu of two would only be in the way.
"""
from __future__ import annotations

from typing import Callable

import streamlit as st

from backend.auth import ADMIN

#: key → (title, icon, url path, group). The first of each role is where signing in lands.
ADMIN_SECTIONS: dict[str, tuple[str, str, str, str]] = {
    "overview": ("Overview", ":material/dashboard:", "", "Work"),
    "run": ("Run an analysis", ":material/play_arrow:", "run", "Work"),
    "results": ("Results", ":material/table_chart:", "results", "Work"),
    "compare": ("Compare two models", ":material/compare_arrows:", "compare", "Work"),
    "library": ("Law library", ":material/library_books:", "library", "Work"),
    "decisions": ("Reviewer decisions", ":material/rule:", "decisions", "Review"),
    "engines": ("Engines and settings", ":material/tune:", "engines", "Set up"),
    "accounts": ("Accounts", ":material/group:", "accounts", "Set up"),
}
RESEARCHER_SECTIONS: dict[str, tuple[str, str, str, str]] = {
    "arrive": ("Choose a country and topic", ":material/public:", "", ""),
    "results": ("Results", ":material/table_chart:", "results", ""),
}


def sections(role: str) -> dict[str, tuple[str, str, str, str]]:
    return ADMIN_SECTIONS if role == ADMIN else RESEARCHER_SECTIONS


def build(role: str, screens: dict[str, Callable[[], None]]):
    """Register this role's sections and return the one to draw. A section the role does not
    have is never registered, so typing its address lands on the first screen instead."""
    pages, groups = {}, {}
    for i, (key, (title, icon, path, group)) in enumerate(sections(role).items()):
        page = st.Page(screens[key], title=title, icon=icon, url_path=path, default=i == 0)
        pages[key] = page
        groups.setdefault(group, []).append(page)
    st.session_state["_pages"] = pages
    return st.navigation(groups, position="sidebar" if role == ADMIN else "hidden")


def go(key: str) -> None:
    """Open a section from a button inside another one."""
    st.switch_page(st.session_state["_pages"][key])
