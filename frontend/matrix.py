"""Coverage matrix — laws down the side, RDTII indicators across the top.

Replaces the vertical list of result cards. A researcher's first question is never "what
did row 14 say"; it is *which indicators are covered, by which law, and where is the gap*.
Three things fall out of the shape for free, and none of them were legible in a list:

  • a gap is an empty column — the thing judges check first
  • overlap is a row crossing several columns — the PDPA meets five indicators at once,
    which is exactly the pattern the official answer key shows
  • confidence is spatial — an amber cell is found by eye, not by working a filter

Rendered as a real bidirectional component (see `components/matrix/index.html`) because
`st.markdown` is write-only: a clicked cell has to be able to tell Python which piece of
evidence to open beside it.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from backend.rdtii.indicators import get_indicators

from . import theme
from .findings import is_absence

_DIR = Path(__file__).resolve().parent / "components" / "matrix"
_matrix = components.declare_component("veritrade_matrix", path=str(_DIR))

# Column headers must survive a 52px column, so no single word may exceed nine characters
# — a longer one either forces the column wide (and the ninth indicator scrolls off) or
# gets broken mid-word, which reads as a rendering bug. The number is the authoritative
# label; the full official title rides along in the header tooltip, in the key printed
# under the matrix, and in the evidence panel.
SHORT: dict[str, str] = {
    "P6-I1": "Ban",
    "P6-I2": "Storage",
    "P6-I3": "Servers",
    "P6-I4": "Transfer",
    "P7-I1": "Framework",
    "P7-I2": "Cyber",
    "P7-I3": "Retention",
    "P7-I4": "DPO+DPIA",
    "P7-I5": "Gov access",
}

_TOKEN_KEYS = ("--paper", "--paper-2", "--ink", "--ink-soft", "--ink-faint", "--rule",
               "--rule-soft", "--accent", "--accent-ink", "--good", "--warn", "--bad",
               "--good-soft", "--warn-soft", "--bad-soft", "--panel", "--panel-2",
               "--shadow", "--ring")


def _tokens() -> dict[str, str]:
    """The component is an iframe and cannot inherit the page's CSS variables, so the
    active palette is passed in and re-declared on its own :root."""
    block = theme.DARK if theme.is_dark() else theme.LIGHT
    out: dict[str, str] = {}
    for part in block.replace("\n", "").split(";"):
        name, _, value = part.partition(":")
        name, value = name.strip(), value.strip()
        if name in _TOKEN_KEYS:
            out[name] = value
    return out


def num(indicator_id: str) -> str:
    """`P6-I1` -> `6.1`, the form the methodology and the judges' database both use."""
    try:
        pillar, ind = indicator_id.split("-")
        return f"{pillar[1:]}.{ind[1:]}"
    except (ValueError, IndexError):
        return indicator_id


def band(confidence: float) -> str:
    """Confidence band as a letter the component maps to a colour, matching the app's
    existing cut-offs — auto-accept at 0.85, set aside below 0.60."""
    return "g" if confidence >= 0.85 else "a" if confidence >= 0.60 else "r"


def cell_mappings(mappings, cell_key: str | None, is_no_evidence) -> list:
    """Every mapping behind one cell ("<law>|<indicator>"): measures first, strongest first,
    then absence citations, then "nothing found" placeholders.

    The ONE ordering both sides use: the matrix labels a cell with the first of these and the
    evidence panel opens on the first of these. Two rules used to exist — the cell kept the
    last weak reading it saw, the panel took the first match — so a cell reading §111M opened
    s. 205G.
    """
    if not cell_key or "|" not in cell_key:
        return []
    law, _, ind = cell_key.partition("|")
    return sorted((m for m in mappings if m.law_name == law and m.indicator_id == ind),
                  key=lambda m: (is_no_evidence(m), is_absence(m), -m.confidence_score))


def is_measure_cell(cell: dict | None) -> bool:
    """A cell that counts towards an indicator: not empty, not "nothing found", not absent."""
    return bool(cell) and cell["s"] not in ("n", "x")


def column_state(rows: list[dict], indicator_id: str) -> tuple[int, int]:
    """(laws with a measure, laws cited as not imposing it) for one column. The component
    draws its footer from the same rule."""
    cells = [r["cells"].get(indicator_id) for r in rows]
    return (sum(1 for c in cells if is_measure_cell(c)),
            sum(1 for c in cells if c and c["s"] == "x"))


def build_rows(mappings, is_no_evidence, host, checked=frozenset()) -> list[dict]:
    """Group mappings into one row per law, keyed by indicator.

    A "no provision found" placeholder is not evidence — it is a stated negative, so it
    gets its own neutral band ("n") rather than being coloured by its 0.0 confidence,
    which would paint an honest finding red.

    A cell holding only absence citations gets its own state ("x"): the law is cited to show
    the measure is NOT imposed, so it is neither a finding nor a gap, and its confidence is
    not coloured.

    `checked` holds the mapping ids a reviewer has decided on; a cell whose every row that
    needed a check has one carries a tick.
    """
    rows: dict[str, dict] = {}
    for m in mappings:
        rows.setdefault(m.law_name, {
            "law": m.law_name,
            "ref": getattr(m, "law_number", "") or "",
            "host": host(m.source_url),
            "cells": {},
        })
    for row in rows.values():
        for ind in {m.indicator_id for m in mappings if m.law_name == row["law"]}:
            cands = cell_mappings(mappings, f'{row["law"]}|{ind}', is_no_evidence)
            m = cands[0]
            no_ev = is_no_evidence(m)
            absent = not no_ev and is_absence(m)
            extra = sum(1 for x in cands[1:] if not is_no_evidence(x))
            extra_absent = sum(1 for x in cands[1:] if not is_no_evidence(x) and is_absence(x))
            row["cells"][ind] = {
                "s": "n" if no_ev else "x" if absent else band(m.confidence_score),
                "t": "none" if no_ev else (m.article_section or "—"),
                # The short form is computed HERE, not in the component: it has to parse Han
                # numerals, and a citation converter that nothing can unit-test is how §21
                # became §201.
                "r": short_ref("none" if no_ev else (m.article_section or "—")),
                "k": extra,
                "c": bool(checked) and (m.mapping_id in checked) and all(
                    x.mapping_id in checked for x in cands
                    if x.review_status.value == "pending_review"),
                "band": ("no provision found" if no_ev else
                         ("stated absent: cited to show the measure is not imposed" if absent
                          else f"confidence {m.confidence_score:.2f}")
                         + (f", {extra} more provision{'s' if extra > 1 else ''} in this law"
                            if extra else "")
                         + (f" ({extra_absent} cited as not imposing it)"
                            if extra_absent and not absent else "")),
            }

    # Laws first by how many indicators they carry, then alphabetically: the workhorse
    # statute (usually the data-protection act) lands at the top where it belongs.
    ordered = sorted(rows.values(),
                     key=lambda r: (-sum(1 for c in r["cells"].values() if is_measure_cell(c)),
                                    r["law"].lower()))
    return ordered


def indicator_columns(pillars, only=None) -> list[dict]:
    """One column per indicator; `only` keeps those a run limited to single indicators assessed.
    Outside pillars 6 and 7 the header is the number, and the title is in the tooltip."""
    return [
        {"id": i.indicator_id, "num": num(i.indicator_id),
         "title": i.title, "short": SHORT.get(i.indicator_id, "")}
        for p in pillars for i in get_indicators(p) if only is None or i.indicator_id in only
    ]


_HAN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_HAN_UNIT = {"十": 10, "百": 100, "千": 1000}
_CN_ARTICLE = re.compile(r"第\s*([零〇一二三四五六七八九十百千两\d\s]+)\s*(条|章|节)")
_MN_ARTICLE = re.compile(r"^(\d+(?:\.\d+)*)\s*-?\s*(?:д[үу]г[эа]{0,2}р|дэх|дахь)", re.I)

# Words that introduce the article itself. All of them become "§": the column is read
# vertically, and the word is the same on every row of a country.
_ARTICLE_WORD = re.compile(
    r"^(?:sections?|sec\.?|ss?\.?|articles?|art\.?|regulations?|reg\.?|rules?|clauses?"
    r"|pasal|статья|статьи|ст\.?|มาตรา|ข้อ|ມາດຕາ|§+)\s*(?=\d)", re.I)
# Other parts of a law keep a short word, because "Part 2" is not section 2.
_PART_WORD = [
    (re.compile(p, re.I), short) for p, short in (
        (r"^divisions?\b", "Div"), (r"^parts?\b|^bagian\b", "Pt"),
        (r"^chapters?\b|^bab\b|^глава\b|^หมวด|^ໝວດ", "Ch"),
        (r"schedules?\b", "Sch"), (r"^(?:annex(?:ure)?|appendix)\b|^ภาคผนวก", "Anx"),
        (r"^lampiran\b", "Lam"), (r"^penjelasan\b", "Pen"), (r"^paragraphs?\b", "¶"),
        (r"^приложение\b", "Пр"),
    )]
_RU_POINT = re.compile(r"\bпункт\w*\s*(\d+(?:\.\d+)*)", re.I)
_LETTER_POINT = re.compile(r",\s*([A-Z]\.\d+(?:\.\d+)*)")      # "Lampiran I, A.10"
_ORDINAL = {w: i for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1)}
_NUMBER = re.compile(r"(\d+(?:\.\d+)*)\s?([A-Z]{0,4}\b)?")
_ROMAN = re.compile(r"\b([IVXLC]+)\b")
#: The widest label the 52px cell shows whole (the component narrows the type above six).
CHIP_MAX = 8


def han_number(text: str) -> int | None:
    """Read a Chinese numeral. 二十一 → 21, 一百零八 → 108, 四十 → 40.

    Positional by multiplier, not by digit. Treating the characters as a digit string turns
    article 21 into 201 — which is a real article of some other law, so the mistake reads as
    a plausible citation rather than as a rendering fault.
    """
    text = re.sub(r"\s+", "", text or "")
    if not text:
        return None
    if text.isdigit():
        return int(text)
    total = section = digit = 0
    for ch in text:
        if ch in _HAN_DIGIT:
            digit = _HAN_DIGIT[ch]
        elif ch in _HAN_UNIT:
            section += (digit or 1) * _HAN_UNIT[ch]
            digit = 0
        else:
            return None
    return (total + section + digit) or None


def _western_digits(text: str) -> str:
    """Thai ๑๓๒ and Lao ໑໓໒ as 132. Han numerals are not digits; `han_number` reads those."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii()
                   and unicodedata.digit(c, None) is not None else c for c in text)


def _fit(label: str, number: str) -> str:
    """`label` + `number`, shortening the LABEL until it fits. The number is never cut."""
    for joined in (f"{label} {number}", f"{label}{number}", f"{label[:2]}{number}"):
        if len(joined) <= 6:
            return joined
    return f"{label[:1]}{number}" if len(number) < CHIP_MAX else number


def short_ref(text: str) -> str:
    """The citation as it appears in a 52px matrix cell: always the article NUMBER.

    Every jurisdiction is reduced to the same shape, §N, because the column is read
    vertically and a mix of "§199", "第二十一条", "Pasal 28" and "14 дүгээр зүйл" cannot be
    compared at a glance. Numerals are converted, never truncated: "第二十" is not a shorter way
    of writing article 21, it is article 20. A part of a law that is not an article (a
    schedule, a division, an annex) keeps a short word before its number. The full citation is
    in the cell's tooltip and in the evidence panel.
    """
    t = _western_digits((text or "").strip())
    if not t or t == "—":
        return "·"
    if t == "(document)":
        return "doc"
    if t.lower() in ("none", "n/a"):
        return t
    m = _CN_ARTICLE.match(t)
    if m and (n := han_number(m.group(1))):
        return f"§{n}" if m.group(2) == "条" else f"Ch {n}"
    m = _MN_ARTICLE.match(t)
    if m:
        return f"§{m.group(1)}"
    m = _RU_POINT.search(t)             # "Правила, пункт 28": the point is the citation
    if m:
        return _fit("п.", m.group(1))
    m = _LETTER_POINT.search(t)
    if m:
        return m.group(1)

    word = _ARTICLE_WORD.match(t)
    label = "§" if word else ""
    head = t[word.end():] if word else t
    if not word:
        for pattern, short in _PART_WORD:
            if pattern.search(t):
                label = short
                break
    head = re.sub(r"\(.*$", "", head).strip()      # "(part 2 of 5)", "(1)(a)"
    ordinal = _ORDINAL.get(head.split(" ")[0].lower()) if head else None
    if ordinal and label:
        return _fit(label, str(ordinal))
    m = _NUMBER.search(head)
    if m:
        number = m.group(1) + (m.group(2) or "")
        if label == "§" or m.start() == 0:
            more = "+" if re.match(r"\s*[–—-]\s*\d", head[m.end():]) else ""
            return f"§{number}{more}"
        if label and "," in head[:m.start()]:   # "Schedule, paragraph 16" is not schedule 16
            label += "¶"
        return _fit(label or head[:m.start()].strip(" .,:-")[:3], number)
    m = _ROMAN.search(head) if label else None
    if m:
        return _fit(label, m.group(1))
    return label if label else head[:6].strip() or t[:6]


def coverage_matrix(rows: list[dict], indicators: list[dict],
                    selected: str | None = None, key: str = "matrix") -> str | None:
    """Render the matrix. Returns `"<law name>|<indicator id>"` for the chosen cell, or
    `selected` when nothing new was clicked this run."""
    try:
        chosen = _matrix(rows=rows, indicators=indicators, selected=selected,
                         tokens=_tokens(), key=key, default=selected)
    except Exception:
        return selected              # never let a component failure break a finished run
    return chosen or selected
