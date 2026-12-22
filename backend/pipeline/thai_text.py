"""Thai as PDF files store it, put back into the letters the page shows.

Three things go wrong between a Thai page and its text layer. Each repair below has one possible
answer; nothing is guessed from a dictionary.

  * The vowel am (ำ) loses its ring: the Royal Gazette's files hold "ก าหนด", letter, SPACE, aa,
    for กำหนด. No Thai word has a space before aa, so the space is the missing ring.
  * Older fonts put the marks they draw higher or further left at private code points
    (U+F700-F71A, the fixed table Windows' Thai fonts use).
  * A reader that orders letters by where they are drawn puts a mark after the NEXT letter when it
    overhangs it: "ดงัต่อไปนี้" for ดังต่อไปนี้. `anchor_marks` keeps a mark on the letter the
    file attaches it to.
"""
from __future__ import annotations

import re

_TONES = "\u0e48\u0e49\u0e4a\u0e4b\u0e4c"
_PRIVATE = dict(zip(range(0xF700, 0xF71B), "\u0e10\u0e34\u0e35\u0e36\u0e37" + _TONES + _TONES
                    + "\u0e0d\u0e31\u0e4d\u0e47" + _TONES + "\u0e38\u0e39\u0e3a"))
RINGLESS_AA = re.compile(r"(?<=[\u0e01-\u0e2e])([\u0e48-\u0e4b]?)[ \u00a0]\u0e32")
_MARK = re.compile(r"[\u0e31\u0e34-\u0e3a\u0e47-\u0e4e\uf701-\uf70e\uf710-\uf71a]")

# The gazette's own page heading: "หน้า ๔๐" / "เล่ม ๑๔๐ ตอนพิเศษ ๑๐๗ ง ราชกิจจานุเบกษา ๙ พฤษภาคม ๒๕๖๖"
# Compared without marks: a text layer can hold them anywhere in the line ("หนา ๗ ้ ่").
_GAZETTE_PAGE = re.compile(r"^\s*หนา\s*[๐-๙\d]+\s*$")
_GAZETTE_ISSUE = re.compile(r"^\s*เลม\s*[๐-๙\d]+\s+ตอน.{1,40}?ราชก\s?จจาน\s?เบกษา\s+[๐-๙\d]{1,2}\s+\S+\s+[๐-๙\d]{4}\s*$")


def without_marks(text: str) -> str:
    return _MARK.sub("", text)


def gazette_heading(line: str) -> str:
    """"page", "issue" or "": which line of the gazette's page heading this is."""
    bare = without_marks(line)
    return "issue" if _GAZETTE_ISSUE.match(bare) else "page" if _GAZETTE_PAGE.match(bare) else ""


def is_thai(text: str) -> bool:
    return len(re.findall(r"[\u0e01-\u0e2e]", text[:4000])) >= 20


def repair(text: str) -> str:
    return RINGLESS_AA.sub("\\1\u0e33", text.translate(_PRIVATE))


def strip_gazette_heading(page: str) -> str:
    """`page` without the heading the Royal Gazette prints on top of every page. By its wording and
    place, not by how often it recurs: a one-page announcement carries it once."""
    lines, seen, drop = page.split("\n"), 0, set()
    for i, ln in enumerate(lines):
        if not ln.strip():
            continue
        if gazette_heading(ln):
            drop.add(i)
        seen += 1
        if seen == 3:
            break
    if not any(gazette_heading(lines[i]) == "issue" for i in drop):
        return page
    return "\n".join(ln for i, ln in enumerate(lines) if i not in drop)


def anchor_marks(chars: list[dict]) -> None:
    """Give each Thai mark in pdfplumber's `chars` the place of the letter it follows in the file,
    so that sorting by position cannot move it to the next one. In place."""
    for a, b, c in zip(chars, chars[1:], chars[2:]):     # letter, SPACE, aa: before sorting moves the space
        if b["text"] in (" ", "\u00a0") and c["text"] == "\u0e32" and "\u0e01" <= a["text"] <= "\u0e4b" \
                and abs(a["top"] - c["top"]) < a["height"] and 0 <= c["x0"] - a["x0"] < 2 * a["height"]:
            b["text"], c["text"] = "", "\u0e33"
    chars[:] = [c for c in chars if c["text"]]
    base, k = None, 0
    for c in chars:
        if not _MARK.fullmatch(c.get("text") or ""):
            base, k = c, 0
        elif base is not None and abs(c["top"] - base["top"]) < base["height"] and \
                -base["width"] < c["x0"] - base["x1"] < base["height"]:
            k += 1
            c["x0"] = base["x0"] + 0.001 * k
            c["x1"] = base["x1"]
