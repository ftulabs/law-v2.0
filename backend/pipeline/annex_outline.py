"""Schedules, annexures and forms at the back of an Indian instrument.

A regulation's last number ran on to the end of the file, so an application form was cited as
"Regulation 33", and the form's own "1. Name of applicant" as a second "Regulation 1". Each heading
opens a unit under its own name here: "Schedule II", "First Schedule, Form A", "Annexure 3".

The same words stand in running text ("as specified in ⏎ Schedule II ⏎ of these regulations") and in
the contents list; a heading is a line of its own that no sentence runs into or out of.
"""
from __future__ import annotations

import re

_ORDINALS = ("FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|ELEVENTH|"
             "TWELFTH|THIRTEENTH|FOURTEENTH|FIFTEENTH|SIXTEENTH")
_ORDINAL = f"(?:{_ORDINALS}|{_ORDINALS.title()})"
_OPEN = r"(?m)^[ \t]*(?:\d{0,3}[ ]?\[[ \t]*)?[“\"]?[ \t]*"         # an amendment bracket, a quotation
_TITLE = r"[ \t]*(?:[:—–-][^\n]{0,100}|\[\*+\][^\n]{0,8})?\]?[ \t]*$"
_ID = r"(?:\d{1,2}[A-Z]?|[IVX]{1,5}(?:[ ]?-?[ ]?[A-D])?|[A-Z])"
_ANNEX = re.compile(
    rf"{_OPEN}(?:(?P<ord>(?:(?:THE|The)[ \t]+)?{_ORDINAL}[ \t]+(?:SCHEDULE|Schedule)|(?:{_ORDINALS})\n[ \t]*SCHEDULE)"
    rf"|(?P<word>(?i:schedule|annexure|annex|appendix))[ \t]*[–—-]?[ \t]*(?P<id>{_ID})"
    rf"|(?P<the>(?:THE[ \t]+)?SCHEDULE|ANNEXURE|ANNEX|APPENDIX)){_TITLE}")
_FORM = re.compile(
    rf"{_OPEN}(?P<word>FORM|Form)(?:[ \t]*(?:NO|No)\b\.?)?[ \t.–—-]+"
    r"(?P<id>(?:[A-Z]{1,5}[ \t.–—-]*){0,2}\d{1,2}(?:\.0)?[A-Z]?|[A-Z]{1,5})(?![A-Za-z0-9])"
    r"[ \t]*(?:[:—–-][^\n]{0,100}|[A-Z][a-z][^\n]{0,60})?\]?[ \t]*$")
_PART = re.compile(r"(?m)^[ \t]*(?:PART|Part)[ \t]*[–—-]?[ \t]*(?P<id>[A-H]|[IVX]{1,4})\b"
                   r"(?:[ \t]*[:—–.-][^\n]{0,100})?[ \t]*$")
_PAGE = re.compile(r"\x0c\d+\x0c")
#: how a line ends when the sentence goes on into the next one
_RUNS_ON = re.compile(r"(?:[(,/&]|(?<!:)(?<!: )[–-]|\b(?:in|at|of|to|under|the|and|or|as|on|per|by|with|from|see|this|a|"
                      r"an|is|are|for|also|said|per)|\b(?:Encl|Regulations?|Rules?|Annexures?))$")
#: Headings nearer than this to one another are a contents list.
_LISTED = 200
#: A schedule in the first quarter is the contents list or the order that substitutes it.
_FLOOR = 0.25
_LONG = 20_000


def _stands_alone(text: str, a: int, b: int) -> bool:
    before = _PAGE.sub("", text[max(0, a - 300):a]).rstrip()
    after = _PAGE.sub("", text[b:b + 300]).lstrip()
    if re.search(r"\b(?:SCHEDULE|ANNEX|ANNEXURE|APPENDIX|FORM)\b", text[a:b]):
        # Capitals name the thing itself; a footnote may end on a comma just above it.
        return not _RUNS_ON.search(before.rstrip(",")) and not re.match(r"[.,;:)]", after)
    return not _RUNS_ON.search(before) and not re.match(r"[a-z.,;:)]", after)


def _name(word: str, ident: str) -> str:
    ident = re.sub(r"(?<=[A-Z])[ ]*[-–—. ][-–—. ]*(?=\w)", "-", ident.strip())
    return f"{word.capitalize()} {ident}"


def headings(text: str, forms_alone: bool = True) -> list[tuple[int, str]]:
    """[(position, "Schedule II" | "Schedule II, Part A" | "First Schedule, Form A")] in order.
    `forms_alone`: forms count without a schedule to hold them. Not in a regulator's direction,
    where "Form 2:" opens an item of a list."""
    annexes = []
    for m in _ANNEX.finditer(text):
        if m.start() < _FLOOR * len(text) or not _stands_alone(text, m.start(), m.end()):
            continue
        name = " ".join((m.group("ord") or m.group("the") or "").split()).title() or _name(m.group("word"), m.group("id"))
        annexes.append((m.start(), name, m.group("word"), m.group("id")))
    near = [k + 1 < len(annexes) and annexes[k + 1][0] - annexes[k][0] < _LISTED
            for k in range(len(annexes))]
    listed = {j for k in range(len(annexes) - 1) if near[k] and near[k + 1] for j in (k, k + 1, k + 2)}
    annexes = [a for k, a in enumerate(annexes) if k not in listed]
    # A mixed-case "Annex III" with no Annex I before it is a table cell that names an annex.
    if annexes and not any(a[3] is None or a[2].isupper() or a[3] in ("1", "I", "A") for a in annexes):
        annexes = []
    out: list[tuple[int, str]] = []
    seen: set[str] = set()
    for pos, name, *_ in annexes:
        if name in seen:                                 # a running header, or a later mention
            continue
        seen.add(name)
        out.append((pos, name))
    whole = list(out)
    forms = [(m.start(), _name("form", m.group("id"))) for m in _FORM.finditer(text)
             if _stands_alone(text, m.start(), m.end())]
    if not whole and (not forms_alone or len(forms) < 2 or forms[0][0] < 0.01 * len(text)):
        forms = []
    for pos, name in forms:
        holder = next((n for p, n in reversed(whole) if p <= pos), None)
        name = f"{holder}, {name}" if holder else name
        if name not in seen and not (whole and not holder):
            seen.add(name)
            out.append((pos, name))
    for k, (pos, name) in enumerate(whole):
        end = whole[k + 1][0] if k + 1 < len(whole) else len(text)
        if end - pos < _LONG or any(pos < p < end for p, _ in out):
            continue
        parts = [(m.start(), f"{name}, Part {m.group('id')}") for m in _PART.finditer(text, pos, end)
                 if _stands_alone(text, m.start(), m.end())]
        if len({n for _, n in parts}) == len(parts) > 1:
            out += parts
    kept: list[tuple[int, str]] = []
    for pos, name in sorted(out):
        if kept and name.startswith(f"{kept[-1][1]}, ") and pos - kept[-1][0] < 60:
            pos = kept.pop()[0]                          # "FIRST SCHEDULE ⏎ FORMS ⏎ FORM A"
        kept.append((pos, name))
    return kept


#: The regulation printed after a schedule: an amendment, or the next module of a handbook.
_NEXT = re.compile(r"(?m)^[ \t]*1\.[^\n]{0,40}(?i:short title|title and commencement)")


def merge(text: str, bounds: list[tuple], heads: list[tuple[int, str]]) -> list[tuple]:
    """The boundaries of the body, and from the first annex on one per heading with the numbered
    paragraphs of a schedule under their schedule's name. A form's fields are not paragraphs."""
    if not heads:
        return bounds
    ends = [m.start() for m in _NEXT.finditer(text)]
    if len(heads) == 1 and re.search(r" (?!(?:1|I|A)$)(?:\d+|[IVX]+|[A-Z])$", heads[0][1]):
        ends.append(heads[0][0])       # "Schedule III" by itself was inserted by an amending order
    out = [(p, p, name, False) for p, name in heads]
    module_from: dict[str, int] = {}
    for b in bounds:
        at, holder = next(((p, n) for p, n in reversed(heads) if p <= b[0]), (0, None))
        module = re.search(r"\((?:Module|Part|Chapter|Section) \w+\)$", b[2])
        opened = module and module_from.setdefault(module.group(), b[0])
        if holder is None or (module and opened > at) or any(at <= e <= b[0] + 2 for e in ends):
            out.append(b)
            continue
        number = re.match(r"(?:Paragraph |Clause )?(\d[\w.]*)", b[2])
        if "Form " in holder or any(abs(p - b[0]) <= 2 for p, _ in heads):
            continue
        out.append((b[0], b[0], f"{holder}, paragraph {number.group(1).rstrip('.')}", False)
                   if number else b)
    return sorted(out, key=lambda b: b[0])
