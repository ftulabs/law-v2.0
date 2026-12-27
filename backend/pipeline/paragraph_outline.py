"""Numbered paragraphs of a regulator's directions, guidelines, circulars and licences (English).

An Act numbers its sections once, from 1 to the end. A regulator's handbook starts again in every
module, a licence in every part, and inside a paragraph stands a list that is numbered "1. 2. 3."
too. Read as statute margins, one handbook gave 157 units of which twenty were all "9": a citation
that finds twenty places finds none.

Two rules put that right. Inside one stretch of numbering a list stays in the paragraph
that holds it. And where the count starts again under
a new heading (MODULE NO. 3, PART II, ANNEXURE A), the label names the heading: "Paragraph 9
(Module 3)".

Tried only for a document whose FAMILY is one of these (`extraction._OUTLINED`), never for an Act.
Boundaries are positions in the text passed in; nothing is rewritten.
"""
from __future__ import annotations

import re

MIN_UNITS = 3
#: Mean length under which numbered items are a list (characters).
_LIST_ITEM = 200

# A Reserve Bank direction prints some numbers alone on their line, the text under them ("18." ⏎
# "Data formats"). Unseen, they broke the count: after four in a row no later number continued it,
# and paragraphs 15 to 49 of the Credit Information Companies direction were all "Paragraph 14".
# A footnote mark may stand between the two lines (up to three figures: the customer-identification
# direction carries 164 notes, and read with two its paragraphs 1 to 74 were one, 2026-12-27);
# "lssue" is a scan's "Issue".
_NUMBER = re.compile(r"(?m)^[^\S\n]*(\d{1,3})(?:([.)])(?![\d.])[^\S\n]*(?=[A-Z“\"‘'(\[])"
                     r"|(\.)[^\S\n]*\n\s*(?:\d{1,3}[^\S\n]*\n\s*)?(?=[A-Z“\"‘'(\[]|l[ns][a-z]))")
_HEAD = re.compile(
    r"(?m)^[^\S\n]*(MODULE|PART|CHAPTER|SECTION|ANNEXURE|ANNEX|APPENDIX|SCHEDULE)"
    r"(?:[^\S\n]+NO)?[^\S\n.:–-]{0,3}[.:–-]?[^\S\n]*(\d{1,2}|[IVXL]{1,6}|[A-Z])(?![A-Za-z0-9])[^\n]{0,100}$")
#: a contents line: dot leaders, or a heading that ends in its page number or page range
_CONTENTS = re.compile(r"[.…·]{3,}[ ]*\d*[ ]*$|\s\d{1,3}\s*[-–]\s*\d{1,3}\s*$")
_ANNEXED = {"ANNEXURE", "ANNEX", "APPENDIX", "SCHEDULE"}


def _line(text: str, pos: int) -> str:
    end = text.find("\n", pos)
    return text[pos:end if end >= 0 else len(text)]


def _is_list(run: list[tuple[int, int]], end: int) -> bool:
    """Short items one under the other: a list inside a paragraph, not paragraphs."""
    return (end - run[0][0]) / len(run) < _LIST_ITEM


def _counts(cands: list[tuple[int, int]], end: int) -> list[list[tuple[int, int]]]:
    """The counts among numbered lines [(position, number)] that number PARAGRAPHS, in order.

    A "1." below paragraph 4 opens either a list inside paragraph 4 or a new count (an annex
    under no heading we know). It was a list when the outer count is taken up again after it, or
    when its items are short; a new count is returned as a second run. A missing number or two is
    a heading the text layer lost; a number that continues no count is a line wrap."""
    done: list[list] = []
    stack: list[list] = []
    for c in cands:
        level = None
        for steps in ((1,), (2, 3)):
            level = next((i for i in range(len(stack) - 1, -1, -1)
                          if c[1] - stack[i][-1][1] in steps
                          and all(_is_list(r, c[0]) for r in stack[i + 1:])), None)
            if level is not None:
                break
        if level is not None:
            del stack[level + 1:]
            stack[level].append(c)
        elif c[1] == 1 or (not stack and c[1] <= 3):
            stack.append([c])
    if not stack:
        return []
    base = stack[0]
    for run in stack[1:]:
        k = next((i for i, c in enumerate(run) if i and c[1] == base[-1][1] + 1), None)
        if k and _is_list(run[:k], run[k][0]):
            base += run[k:]                    # the list was read on into the paragraphs after it
        elif len(run) >= MIN_UNITS and not _is_list(run, end):
            done.append(base)
            base = run
    return [*done, base]


def _numbered_lines(text: str) -> list[tuple[int, int, str]]:
    """[(position, number, "." or ")")] of every line that could open a paragraph. Numbers alone on
    their line that run 1, 2, 3 … by themselves are the first column of a table ("1." ⏎ "PSUs" ⏎
    "2." ⏎ "FIs"), and stay in the paragraph above it."""
    out, column, seen = [], 0, False
    for m in _NUMBER.finditer(text):
        n = int(m.group(1))
        if m.group(2):
            column, seen = 0, True
        elif seen and (n == 1 or (column and n in (column, column + 1))):
            column = n
            continue
        else:
            column = 0
        if not _CONTENTS.search(_line(text, m.start(1))):
            out.append((m.start(1), n, m.group(2) or m.group(3)))
    return out


def split(text: str) -> list[tuple[int, str]] | None:
    """[(position, "Paragraph 9 (Module 3)")] in document order; None when fewer than three
    paragraphs stand in the text."""
    marks = _numbered_lines(text)
    heads = [(m.start(1), m.group(1), m.group(2)) for m in _HEAD.finditer(text)]
    last = {(w, n): p for p, w, n in heads}
    listed = [p for p, w, n in heads if last[(w, n)] != p]
    in_contents = any(_CONTENTS.search(_line(text, p)) for p in listed)
    if in_contents:
        # The headings stood in a table of contents first; its numbered lines are not paragraphs.
        body = min((p for p, *_ in heads if p > max(listed)), default=len(text))
        marks = [c for c in marks if not min(listed) <= c[0] < body]
        heads = [h for h in heads if last[h[1:]] == h[0]]
    heads = [h for h in heads if not _CONTENTS.search(_line(text, h[0]))]
    nums = [(p, v) for p, v, _ in marks]
    # A stretch of numbering runs until a heading after which the count starts again at 1.
    stretches: list[list] = [[0, ""]]
    for k, (pos, word, n) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(text)
        first = next((v for p, v in nums if pos < p < end), None)
        if first == 1 or word in _ANNEXED or word == "MODULE":
            stretches.append([pos, f"{word.capitalize()} {n}"])
    out: list[tuple[int, str]] = []
    counted = [name for (a, name), (b, _) in zip(stretches, [*stretches[1:], [len(text), ""]])
               if any(a <= p < b for p, _ in nums)]
    # One count under a heading after a covering letter's own "2." runs on through every later
    # chapter: paragraph 46 stands in Chapter VII, and was cited "(Chapter I)" where it began.
    several = len(counted) > 1 and not (
        len(counted) == 2 and not counted[0] and counted[1].startswith(("Part", "Chapter", "Section")))
    for k, (a, name) in enumerate(stretches):
        b = stretches[k + 1][0] if k + 1 < len(stretches) else len(text)
        here = [c for c in marks if a <= c[0] < b]
        dotted = [c for c in here if c[2] == "."]
        # "1)" numbers a list wherever "1." numbers the paragraphs.
        here = [c[:2] for c in (dotted if len(dotted) > 1 else here)]
        run = [c for r in _counts(here, b) for c in r]
        if (name or not run) and k and (not run or run[0][0] - a > 400):
            out.append((a, name))                      # what stands under the heading itself
        elif run and run[0][0] - a > 1500:
            out.append((a, "Opening text"))            # never dropped without a word
        out += [(p, f"Paragraph {v} ({name})" if name and several else f"Paragraph {v}")
                for p, v in run]
    return out if sum(lab.startswith("Paragraph") for _, lab in out) >= MIN_UNITS else None
