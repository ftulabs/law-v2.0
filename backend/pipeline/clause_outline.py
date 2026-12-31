"""Clause splitting for Malaysian codes of practice, guidelines and standards.

These are not drafted like an Act. An Act numbers its sections at the margin ("26. (1)"); a
code of practice registered with the Personal Data Protection Commissioner, a guideline or a
standard numbers its operative units with DOTTED numbers at the head of a line:

    banking code          PART 3 / 3.1 GENERAL PRINCIPLE / 3.1.1 text … 3.1.4 text …
    licensees' code       PART 3 / 1.0 General Principle / 1.1 text … (restarts in every Part)
    PDP Standard 2015     PART II / 4. Establishment of … / 4.1 text / a TABLE numbered 1., 2. …
    guidelines            PART B: … / 4. Conditions … / 4.2 lead-in: / 4.2.1 lower-case list item

The statute patterns see only "PART 3" there, so a whole Part became one provision (cut every
20,000 characters), and a table row "9. The transfer of personal data …" became "Section 9" —
a section the instrument does not have.

The family is recognised from the text alone — a run of dotted numbers that count upwards, and
more of them than statute margins — never from the title or the URL. Anything else returns
None and keeps the path it had.

Every boundary STARTS at its own number (or at the heading directly above it), so a provision is
a contiguous span of the text that was passed in.
"""
from __future__ import annotations

import re
from collections import Counter

#: Fewer dotted clauses than this and the document keeps the ordinary path.
MIN_CLAUSES = 8

# "3.1.4 Where", "1.1. This", "1.2.5For" (OCR), "1.2.8\nExamples" (number alone on its line).
_DOTTED = re.compile(
    r"(?m)^[^\S\n]*(\d{1,2}(?:\.\d{1,2}){1,3})\.?(?![\d.])(?=[^\S\n]*\n?[^\S\n]*(\S))")
_INTEGER = re.compile(r"(?m)^[^\S\n]*(\d{1,2})(?:\.[^\S\n]*|[^\S\n]+)(?=[A-Z“\"(])[^\n]{3,}$")
_STATUTE_MARGIN = re.compile(r"(?m)^[ \t]*\d{1,4}[A-Za-z]{0,2}\.\s*[‐-―]?\s*\(\d")
# Upper case, alone at the head of a line: "PART 3", "PART B: CONDITIONS", "SCHEDULE 1",
# "APPENDIX II". Prose writes "Part 2", "Schedule 1".
_SCOPE = re.compile(
    r"(?m)^[^\S\n]*(PART|BAHAGIAN|SCHEDULE|JADUAL|APPENDIX|LAMPIRAN|ANNEX|ANNEXURE)"
    r"[^\S\n]+([0-9]{1,2}|[IVX]{1,5}|[A-Z])(?![A-Za-z0-9])[^\n]{0,120}$")
# In title case only as the first line of a page and with nothing beside it.
_SCOPE_AT_PAGE_TOP = re.compile(
    r"\x0c\d+\x0c\s*(Schedule|Jadual|Appendix|Lampiran|Annex|Annexure)"
    r"[^\S\n]+([0-9]{1,2}|[IVX]{1,5}|[A-Z])[^\S\n]*(?=\n)")
_PARTS = {"PART", "BAHAGIAN"}
_ROMAN = {"I": 1, "V": 5, "X": 10}
_PAGE = re.compile(r"\x0c\d+\x0c")
_SENTENCE = re.compile(r"[a-z)][.;:](?:\s|$)")


def _scope_key(word: str, n: str) -> tuple[bool, str]:
    """(is a Part, its number) — "PART II" and "BAHAGIAN 2" are one Part in two languages."""
    if n.isdecimal():
        v = n
    elif all(c in _ROMAN for c in n):
        vals = [_ROMAN[c] for c in n]
        v = str(sum(-a if i + 1 < len(vals) and a < vals[i + 1] else a
                    for i, a in enumerate(vals)))
    else:
        v = n
    return word in _PARTS, v


def _follows(prev: tuple, cur: tuple) -> bool:
    """`cur` can be the next clause after `prev`: later in the outline, and not far later (a
    few numbers may be missing — an OCR'd "2.1.3S", a heading the text layer lost)."""
    if cur <= prev:
        return False
    i = next((i for i in range(min(len(prev), len(cur))) if prev[i] != cur[i]), len(prev))
    before = prev[i] if i < len(prev) else 0
    return cur[i] - before <= 4 and all(c <= 3 for c in cur[i + 1:])


def _best_run(cands: list[tuple]) -> list[tuple]:
    """The longest chain of candidates that counts upwards. A cross-reference that a line wrap
    put at the head of a line ("8.3 and 8.4 in relation to …") would otherwise block every real
    clause between it and its own number."""
    n = len(cands)
    if not n:
        return []
    best, prev = [1] * n, [-1] * n
    for j in range(n):
        for i in range(j - 1, max(-1, j - 60), -1):
            if best[i] + 1 > best[j] and _follows(cands[i][0], cands[j][0]):
                best[j], prev[j] = best[i] + 1, i
    j = max(range(n), key=lambda x: (best[x], -x))
    out = []
    while j >= 0:
        out.append(cands[j])
        j = prev[j]
    return out[::-1]


def _runs(cands: list[tuple]) -> list[list[tuple]]:
    """Split at every return to clause 1 (a second language version, an annexed form)."""
    groups: list[list[tuple]] = [[]]
    for c in cands:
        num = c[0]
        if groups[-1] and num[0] == 1 and all(x <= 1 for x in num[1:]) \
                and max(g[0] for g in groups[-1]) > (1, 1, 9):
            groups.append([])
        groups[-1].append(c)
    return [r for r in (_best_run(g) for g in groups) if r]


def _drop_list_items(cands: list[tuple]) -> list[tuple]:
    """A numbered LIST ("4.2.1 data subject has given consent;") is not a set of clauses: its
    items open in lower case and mean nothing without the lead-in, so they stay in the parent."""
    kids: dict[tuple, list[bool]] = {}
    for num, _pos, ch in cands:
        kids.setdefault(num[:-1], []).append(ch.islower())
    lists = {p for p, low in kids.items() if len(p) >= 2 and sum(low) * 3 >= len(low)}
    return [c for c in cands
            if not any(c[0][:d] in lists for d in range(2, len(c[0]))) and not c[2].islower()]


def _clean_len(text: str, a: int, b: int) -> int:
    return len(_PAGE.sub("", text[a:b]).strip())


def _line_start(text: str, pos: int) -> int:
    return text.rfind("\n", 0, pos) + 1


def _heading_above(text: str, pos: int, floor: int, repeated: frozenset = frozenset()) -> int:
    """Start of an unnumbered heading on the line above `pos` ("Form And Type Of Consent"),
    else `pos`. Title-case with no closing punctuation — anything else is the previous
    clause's own text, and moving it would take words out of that clause. A page break may lie
    between the heading and its clause; a line printed on page after page is no heading."""
    end = pos - 1
    while end > floor:
        if _PAGE.sub("", text[max(_line_start(text, end), floor):end]).strip():
            break
        end = max(_line_start(text, end), floor) - 1
    if end <= floor:
        return pos
    start = max(_line_start(text, end), floor)
    line = re.sub(r"^\([A-Z]\)[ \t]+", "", text[start:end].strip())     # "(B) RIGHT TO CORRECT …"
    words = re.findall(r"[A-Za-z][A-Za-z'’-]*", line)
    if (not (3 <= len(line) <= 90) or line[-1] in ".;:," or not line[0].isupper() or not words
            or line in repeated):
        return pos
    small = {"and", "or", "the", "of", "to", "for", "in", "on", "by", "a", "an", "with", "from",
             "dan", "atau", "di", "ke", "bagi", "untuk", "yang"}
    if line[-1] != "?" and (words[-1].lower() in small or any(
            w[0].islower() and w.lower() not in small for w in words)):
        return pos                                 # a question is a heading in any case
    # The line above the heading must close its own sentence, or this is a wrapped line that
    # happens to be capitalised ("… Personal Data\nProtection Act").
    above = text[max(_line_start(text, start - 1), floor):start].strip() if start > floor else ""
    if above and above[-1] not in ".;:!?)”\"" and not _PAGE.fullmatch(above):
        return pos
    return start


def _segment(text: str, a: int, b: int, run: list[tuple]) -> list[tuple]:
    """[(start, "3.1.4")] for one outline run inside text[a:b]: the dotted clauses plus the
    integer headings around them, headings folded into the clause they introduce."""
    ints = [(int(m.group(1)), m.start(1)) for m in _INTEGER.finditer(text, a, b)]
    units: list[tuple[int, tuple]] = []
    last_end, last_top = a, 0
    for num, pos, _ch in run:
        top = num[0]
        if top != last_top:
            # Between clause 4.x and 6.1 lie heading 5 (which may have no dotted clause at all,
            # "2. Interpretation") and heading 6. Taken from the bottom up, because a table's
            # own rows "1., 2. … 6." sit above the real heading.
            hi = pos
            found = []
            for want in range(top, max(last_top, top - 4), -1):
                hit = next((p for n, p in reversed(ints) if n == want and last_end < p < hi), None)
                # Clause 3.1 follows its heading directly; a "3." pages above it is a list item.
                if hit is None or (want == top and hi - hit > 1500):
                    if want == top:
                        continue
                    break
                found.append((hit, (want,)))
                hi = hit
            units += reversed(found)
        units.append((pos, num))
        last_end, last_top = pos, top
    # Closing headings with no dotted clause ("9. CODE REVIEW", "10. CONCLUSION"). A table row
    # also reads "8. …", but row 7 comes before it.
    want, floor = last_top + 1, last_end
    while True:
        hit = next((p for n, p in ints if n == want and p > floor), None)
        if hit is None or (want == last_top + 1
                           and any(n == want - 1 and last_end < p < hit for n, p in ints)):
            break
        units.append((hit, (want,)))
        floor, want = hit, want + 1

    # A heading is folded into its first child when it says nothing of its own.
    out: list[tuple[int, str]] = []
    carry = None
    for i, (pos, num) in enumerate(units):
        start = carry if carry is not None else pos
        nxt = units[i + 1] if i + 1 < len(units) else None
        if nxt:
            child = nxt[1][:len(num)] == num or (num[-1] == 0 and nxt[1][:-1] == num[:-1])
            body = _PAGE.sub("", text[pos:nxt[0]]).strip()
            if child and len(body) <= 200 and not _SENTENCE.search(body):
                carry = start
                continue
        carry = None
        out.append((start, ".".join(map(str, num))))
    return out


def _own_parts(heads: list[tuple], cands: list[tuple], total: int) -> list[tuple]:
    """Drop the PART headings that belong to a schedule: a form annexed to a code has a "PART I"
    of its own, and is still "Schedule 1". After an annex, a PART is the instrument's own when
    it takes up the numbering where the body left it, or holds clauses (the other language)."""
    out: list[tuple] = []
    annexed, last = False, 0
    for i, (pos, word, n) in enumerate(heads):
        if word in _PARTS:
            key = _scope_key(word, n)[1]
            num = int(key) if key.isdecimal() else ord(key) - 64
            end = heads[i + 1][0] if i + 1 < len(heads) else total
            if annexed and num != last + 1 and sum(pos <= c[1] < end for c in cands) < 3:
                continue
            annexed, last = False, num
        else:
            annexed = True
        out.append((pos, word, n))
    return out


def split(text: str) -> list[tuple[int, str]] | None:
    """[(start, label)] in document order, or None when the document is not of this family.

    Labels: "Clause 3.1.4"; "Clause 5.5 (Part 3)" when clause numbers restart in every Part, so
    that two different clauses never carry one citation; "Schedule 1, paragraph 45" and
    "Appendix 2, clause 2.1" for what is annexed; "Part 2" for a Part with no clause at all."""
    cands = [(tuple(int(x) for x in m.group(1).split(".")), m.start(1), m.group(2))
             for m in _DOTTED.finditer(text)]
    cands = _drop_list_items([c for c in cands if len(c[0]) <= 3])
    if len(cands) < MIN_CLAUSES or len(cands) <= len(_STATUTE_MARGIN.findall(text)):
        return None

    heads = sorted((m.start(1), m.group(1).upper(), m.group(2))
                   for rx in (_SCOPE, _SCOPE_AT_PAGE_TOP) for m in rx.finditer(text))
    heads = _own_parts(heads, cands, len(text))
    lines = Counter(l.strip() for l in text.split("\n"))
    repeated = frozenset(l for l, c in lines.items() if c >= 4)
    cuts = [(0, None, "")] + heads
    segs = []
    for i, (pos, word, n) in enumerate(cuts):
        end = cuts[i + 1][0] if i + 1 < len(cuts) else len(text)
        runs = _runs([c for c in cands if pos <= c[1] < end])
        segs.append([pos, end, word, n, runs])
    body = [s for s in segs if s[2] is None or s[2] in _PARTS]
    if sum(len(r) for s in body for r in s[4]) < MIN_CLAUSES:
        return None

    # Do clause numbers restart from Part to Part?
    seen: dict[tuple, str] = {}
    clash = 0
    for s in body:
        if s[2] is None:
            continue
        key = _scope_key(s[2], s[3])[1]
        for num in {c[0] for r in s[4] for c in r}:
            clash += seen.setdefault(num, key) != key
    scoped = clash >= 3

    out: list[tuple[int, str]] = []
    for pos, end, word, n, runs in segs:
        is_part = word is None or word in _PARTS
        unit = f"{word.title()} {n}" if word else ""
        units: list[tuple[int, str]] = []
        for k, run in enumerate(runs):
            lo = pos if k == 0 else run[0][1]
            hi = runs[k + 1][0][1] if k + 1 < len(runs) else end
            if not is_part and len(run) < 2:
                continue
            got = _segment(text, lo, hi, run)
            # A contents list repeats the outline with nothing between the entries.
            if len(got) >= 4:
                gaps = sorted(_clean_len(text, got[i][0], got[i + 1][0])
                              for i in range(len(got) - 1))
                if gaps[len(gaps) // 2] < 90:
                    continue
            units += got
        if is_part:
            named = [(p, f"Clause {lab}" + (f" ({unit})" if scoped and word else ""))
                     for p, lab in units]
        elif units:
            named = [(p, f"{unit}, clause {lab}") for p, lab in units]
        else:
            named = [(p, f"{unit}, paragraph {k}") for p, k in _paragraphs(text, pos, end)]
        first = named[0][0] if named else end
        if word:
            lead = _PAGE.sub("", text[pos:first]).strip()
            if named and len(lead) <= 300 and not (_SENTENCE.search(lead) and len(lead) > 200):
                named[0] = (pos, named[0][1])          # "PART 1 / INTRODUCTION" heads clause 1
            elif not named and is_part and any(
                    s[0] > pos and s[2] in _PARTS and s[4]
                    and _scope_key(s[2], s[3]) == _scope_key(word, n) for s in segs):
                pass                                   # its entry in the contents list
            elif len(lead) >= 200 or (named and not is_part) or _SENTENCE.search(lead):
                named.insert(0, (pos, unit))
        floor = pos
        for p, lab in named:
            out.append((_heading_above(text, _line_start(text, p), floor, repeated)
                        if p != pos else p, lab))
            floor = p
    if len(out) < 3:
        return None
    # What the front matter ends with must not run into the first clause, and what precedes the
    # first boundary (cover, contents list) is not a provision — as on every other path. But a
    # contents list BETWEEN two boundaries would trail the clause before it, so a scope heading
    # that produced nothing still closes the previous provision.
    empty = [(pos, "") for pos, _e, word, _n, _r in segs
             if word and not any(pos <= p < _e for p, _l in out)]
    return sorted(out + empty)


def _paragraphs(text: str, a: int, b: int) -> list[tuple[int, int]]:
    """Paragraphs 1, 2, 3 … of a schedule, when it is numbered that way throughout."""
    want, out = 1, []
    for m in _INTEGER.finditer(text, a, b):
        if int(m.group(1)) == want and re.match(r"\s*\d+\.", m.group(0)):
            out.append((m.start(1), want))
            want += 1
    return out if len(out) >= 3 else []
