"""Thai notices and guidelines numbered as an outline: "1", "3.1", "๕.๒.๑", with no ข้อ and no มาตรา.

The Bank of Thailand's notifications, the privacy committee's guidelines and the cybersecurity plans
are written this way. Nothing saw their numbers, so eight of the 83 Thai documents of the 2026-12-24
run reached the grader as passages or as one block.

A number at a line start is weak evidence — a date, "90 วัน" and every nested list open lines the same
way — so the outline is the longest chain in which each number follows from the one before it: the
first child (5.2 → 5.2.1), the next sibling (5.2.1 → 5.2.2) or the next of a parent (5.2.2 → 5.3).
Boundaries are positions in the text passed in; nothing is rewritten.
"""
from __future__ import annotations

import re

MIN_UNITS = 4
_DEPTH = 3                 # 2.5.5.1 stays inside 2.5.5
_MAX_LINES = 1500
_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_LINE = re.compile(
    r"(?m)^[ \t]*(?:ข้อ[ \t]*)?(?P<n>[๐-๙\d]{1,2}(?:\.[๐-๙\d]{1,2}){0,4})(?P<dot>\.?)(?![\d๐-๙./)])[ \t]*"
    r"(?=[\"“‘(]?[ก-ฮเ-ไA-Za-z])(?P<rest>[^\n]*)$")
#: "90 วันนับแต่…", "8 สิงหาคม 2568": a quantity or a date, not a heading
_QUANTITY = re.compile(
    r"(?:วัน|เดือน|ปี|ชั่วโมง|นาที|ล้าน|บาท|ครั้ง|คน|ราย|ประเภท|มกราคม|กุมภาพันธ์|มีนาคม|เมษายน|พฤษภาคม|"
    r"มิถุนายน|กรกฎาคม|สิงหาคม|กันยายน|ตุลาคม|พฤศจิกายน|ธันวาคม)")
_CONTENTS = re.compile(r"[.…]{4,}[ ]*[๐-๙\d]*[ ]*$|[ \t][๐-๙\d]{1,3}[ \t]*$")


def is_thai(text: str) -> bool:
    letters = re.findall(r"[^\W\d_]", text)
    return bool(letters) and sum("ก" <= c <= "๛" for c in letters) > 0.2 * len(letters)


def _follows(a: tuple, b: tuple) -> bool:
    if b[:-1] == a and b[-1] == 1:
        return True
    k = len(b) - 1
    if len(a) > k and b[:k] == a[:k] and b[k] == a[k] + 1:
        return True
    # "๒" itself lost by the text layer: 1.4 → 2.1
    return len(b) == 2 and b == (a[0] + 1, 1)


def _outlines(lines: list[tuple]) -> list[list[tuple]]:
    """The longest outline among the lines, and any that stand before or after it: a notice, then
    the standard attached to it, each counting from 1."""
    if len(lines) < MIN_UNITS:
        return []
    best: list[float] = []
    back: list[int | None] = []
    for i, (_, n, _raw) in enumerate(lines):
        score, prev = (1.0, None) if n[0] <= 3 and all(x == 1 for x in n[1:]) else (0.0, None)
        for j in range(i - 1, -1, -1):
            if not best[j] or not _follows(lines[j][1], n):
                continue
            flat = len(n) == 1 == len(lines[j][1])
            # the 4 of a list 1, 2, 3 inside 3.2 does not continue the outline
            if len(n) == 1 < len(lines[j][1]) and i - 1 != j and lines[i - 1][1] == (n[0] - 1,):
                continue
            got = best[j] + (0.25 if flat else 1.0)
            if got > score:
                score, prev = got, j
        best.append(score)
        back.append(prev)
    chain, i = [], best.index(max(best))
    last = i
    while i is not None:
        chain.append(lines[i])
        first, i = i, back[i]
    if len(chain) < MIN_UNITS:
        return []
    return [*_outlines(lines[:first]), chain[::-1], *_outlines(lines[last + 1:])]


def split(text: str) -> list[tuple[int, str]] | None:
    """[(position, "ข้อ 5.2.1")] in document order; None when no outline stands in the text."""
    lines = []
    for m in _LINE.finditer(text):
        n = tuple(int(x) for x in m.group("n").translate(_DIGITS).split("."))
        if len(n) > _DEPTH or 0 in n or _CONTENTS.search(m.group("rest")):
            continue
        if len(n) == 1 and not m.group("dot") and _QUANTITY.match(m.group("rest")):
            continue
        lines.append((m.start(), n, m.group("n")))
    chains = _outlines(lines[:_MAX_LINES])
    # Flat numbers alone are an outline only when nothing better stands in the text (a cover letter
    # lists the notices it encloses) and there is text under them (a list of names has none).
    chains = ([c for c in chains if sum("." in raw for _, _, raw in c) >= 2]
              or [c for c in chains if (c[-1][0] - c[0][0]) / len(c) >= 200][:1])
    if not chains:
        return None
    out = [(pos, f"ข้อ {raw}" if k == 0 else f"ภาคผนวก, ข้อ {raw}")
           for k, chain in enumerate(chains) for pos, _, raw in chain]
    if len(text[:out[0][0]].strip()) > 300:
        out.insert(0, (0, "Opening text"))             # never dropped without a word
    return out
