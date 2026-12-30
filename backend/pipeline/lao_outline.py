"""Lao statutes: the articles ("ມາດຕາ N") of a text read from a scan.

The gazette publishes scans and legacy-font files, so this text comes from OCR, and the reader
gets the heading slightly wrong in the same few ways: "ມາດຕໆ 5", "ມາດດຕາ 8", "ມາວຕາ 24", a digit
for a digit ("ມາດຕາ 83" between 52 and 54), and a letter for a digit ("ມາດຕາ ອອ" for 33). Only the
LABEL is put right, from the articles on either side; the text of a provision stays exactly as it
was read.
"""
from __future__ import annotations

import re

#: A few marks may stand before the heading word, but no Lao letter except a doubled ມ / ນ.
_LEAD = r"(?m)^[^\n຀-໿]{0,4}[ນມ]?"
#: The heading word as read. "ມາດຕະການ" (measures) is not it: a number must follow directly.
_HEADING = re.compile(
    _LEAD + r"(?:ມາ[ດວ]{1,2}(?:ຕ[າໆງ]?|ໆ)?(?:9(?=[ \t]+[0-9]))?"
    r"[ \t.]*(?P<n>(?:[0-9໐-໙] (?=[0-9໐-໙]{2}[ \t]*\.))?[0-9໐-໙]{1,3})(?![0-9໐-໙])"
    # the number read as letters: it counts only where the articles around it say which it is
    r"|ມາດຕາ[ \t]+(?:[ອຂຣ“][0-9ອຂຣາ!]{0,2}|ios)(?=[ \t(]))")
#: Now and then the whole word comes out in Latin letters ("vane. 118.", "Lain 52", "DINO) 13.").
#: It counts only where its number is exactly the next one.
_LOST_WORD = re.compile(r"(?m)^(?:[A-Za-z]{3,5}[.)]?|ມ5009)[ \t]+(?P<n>\d{1,3})(?![\d.]\d)")
#: "ມາດຕາ 90 ຂອງ …" — article 90 OF something: a reference that wrapped onto a new line.
_OF = re.compile(r"[ \t]*ຂອງ")
_DIGITS = str.maketrans("໐໑໒໓໔໕໖໗໘໙", "0123456789")
#: The instrument that brings a law into force is printed in front of it with articles of its
#: own. These are the words its second article names it by.
_COVERS = ("ລັດຖະດໍາລັດ", "ມະຕິ")


def headings(text: str) -> list[tuple]:
    """(match, number as read or None, the heading word was lost) for every possible heading."""
    found = [(m, int(m["n"].replace(" ", "").translate(_DIGITS)) if m["n"] else None, False)
             for m in _HEADING.finditer(text) if not _OF.match(text, m.end())]
    found += [(m, int(m["n"]), True) for m in _LOST_WORD.finditer(text)]
    return sorted(found, key=lambda h: h[0].start())


def _number(numbers: list, i: int, want: int) -> int | None:
    """Which article the heading at `i` is, when `want` is the next one expected; else None."""
    n, after = numbers[i], numbers[i + 1:i + 3]
    if n == want:
        return n
    if n is None:
        k = 1
        while i + k < len(numbers) and numbers[i + k] is None:
            k += 1
        ahead = numbers[i + k:i + k + 2]
        fits = ahead[:1] == [want + k] or ahead[1:] == [want + k + 1]
        return want if fits else None
    if want > 1 and (after[:1] == [want + 1] or after[1:] == [want + 2]):
        return want                                          # this article's number, misread
    later = numbers[i:i + 6]
    if want < n <= want + 3 and want not in later:
        return n                                             # a heading or two not read
    if want + 3 < n <= want + 15 and after == [n + 1, n + 2] and want not in later:
        return n                                             # several pages not read
    return None


def split(text: str) -> list[tuple]:
    """Boundaries (start, end of heading, label, False), one per article."""
    found = headings(text)
    if sum(not lost for _, _, lost in found) < 3:            # not a Lao statute: an English one
        return []
    # what the neighbours say is asked of real headings only: a sub-heading "monn 2" must not count
    numbers = [n for _, n, lost in found if not lost]
    runs: list[list[tuple]] = [[]]
    want, i = 1, 0
    for m, n, lost in found:
        if lost:
            number = n if n == want else None
        else:
            if n == 1 and want > 1 and numbers[i + 1:i + 2] == [2]:
                runs.append([])                              # the numbering starts again
                number = 1
            else:
                number = _number(numbers, i, want)
            i += 1
        if number is None:
            continue
        runs[-1].append((m, number))
        want = number + 1

    body = max(runs, key=len)
    out = []
    for k, run in enumerate(runs):
        scope = ""
        if run is not body and run:
            end = runs[k + 1][0][0].start() if k + 1 < len(runs) and runs[k + 1] else len(text)
            opening = text[run[0][0].start():min(end, run[0][0].start() + 1500)]
            named = next((w for w in _COVERS if w in opening), "")
            scope = f"{named or f'ເອກະສານ {k + 1}'}, "
        out += [(m.start(), m.end(), f"{scope}ມາດຕາ {number}", False) for m, number in run]
    return out
