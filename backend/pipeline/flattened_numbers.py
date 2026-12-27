"""Article numbers whose superscript the page lost: "Статья 104" that is Article 10.4.

Russian law numbers an inserted article with a raised figure (10⁴, cited "10.4"). kremlin.ru
prints it as plain text, so Article 10.4 of the information law reads "Статья 104" and Article
104.1 of a code reads "Статья 1041". Measured 2026-12-27 on the 33 documents of one run: 1,024 of
5,310 article headings, every one cited under a number the law does not have, or (four figures
and more) under the number of ANOTHER article.

The order of the articles says which reading is right: after 10 and before 11, "104" is 10.4;
after 103 it is 104. Only the LABEL is corrected. The quoted text stays as the page prints it.
"""
from __future__ import annotations

import re

_NUM = re.compile(r"^(.*?)(\d+)((?:-\d+)?)$", re.S)
_WINDOW = 40          # headings looked back over: a stray one must not break the order
_MAX_JUMP = 60        # articles missing in a row (repealed and not printed) that are believed


def _readings(digits: str) -> list[tuple[int, int]]:
    """(article, inserted number) for every way to read the figures; 0 = nothing inserted."""
    out = [(int(digits), 0)] if len(digits) <= 4 else []
    for k in range(max(1, len(digits) - 2), len(digits)):
        if digits[k] != "0":
            out.append((int(digits[:k]), int(digits[k:])))
    return out


def restore(labels: list[str]) -> list[str]:
    """`labels` in document order, each with its number as the law writes it. A label the order
    does not explain (a cross-reference at a line start) is returned as it came."""
    parsed = []
    for i, label in enumerate(labels):
        m = _NUM.match(label.strip())
        if not m:
            continue
        head, digits, tail = m.groups()
        # "13.111" is 13.11.1: a code that numbers by chapter restarts inside each chapter.
        parsed.append((i, head, digits, int(tail[1:]) if tail else 0))
    out = list(labels)
    chapters: dict[str, list] = {}
    for item in parsed:
        chapters.setdefault(item[1], []).append(item)
    for head, items in chapters.items():
        for (i, _h, digits, tail), got in zip(items, _longest_order(items)):
            if got and got[1]:
                out[i] = f"{head}{got[0]}.{got[1]}" + (f"-{tail}" if tail else "")
    return out


def _longest_order(items: list) -> list:
    """The reading of each item in the longest increasing order, the one with the fewest
    articles skipped among equals; None for an item outside it."""
    states: list[list] = []       # per item: (key, count, -skipped, previous (item, state))
    best = None
    for n, (_i, _h, digits, tail) in enumerate(items):
        here = []
        for art, ins in _readings(digits):
            key = (art, ins, tail)
            top = (1, -bool(ins), None)                       # opens the order (a code's part 2)
            for p in range(max(0, n - _WINDOW), n):
                for s, (pk, count, skipped, _prev) in enumerate(states[p]):
                    jump = max(0, art - pk[0] - 1)
                    if pk < key and jump <= _MAX_JUMP:
                        # An insertion starts at 1 and runs on: 10.1, 10.2 … 14.1 out of nowhere
                        # is likelier article 141 when 140 stands before it.
                        gap = max(0, ins - (pk[1] if pk[0] == art else 0) - 1) if ins else 0
                        cost = jump + (jump and ins and 1) + gap
                        top = max(top, (count + 1, skipped - cost, (p, s)),
                                  key=lambda t: t[:2])
            here.append((key, *top))
        states.append(here)
        for s, st in enumerate(here):
            if best is None or (st[1], st[2]) > best[0]:
                best = ((st[1], st[2]), (n, s))
    got: list = [None] * len(items)
    at = best[1] if best else None
    while at:
        key, _c, _k, prev = states[at[0]][at[1]]
        got[at[0]] = key
        at = prev
    return got
