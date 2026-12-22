"""The quote on the published PDF page: which page, which lines, and a picture of that page.

Two halves:

  * `locate_pages` — pure text work: given the text of each page, where the quote sits. Reports
    the same four states as `quote_locator` (exact / normalised / approximate / not_found), and
    returns character ranges per page, so a quote that runs over a page break is marked on both.
  * the worker — run as `python original_pdf.py`, one short-lived process per question. It turns
    the character ranges into rectangles and renders ONE page.

Why a separate process. PDFium must not be called from two threads at once, and the dashboard's
own process already calls it from the analysis's worker threads (scan detection, page rendering
for OCR). A researcher turning a page during an administrator's run would share that library,
and a crash there would take the run with it. A child process cannot, and it also gives back the
memory an OCR model takes. Every answer is kept on disk, so a page is worked out once.

Why PDFium and not PyMuPDF: pypdfium2 is already a declared dependency with a permissive
licence. PyMuPDF is AGPL and is not in requirements.txt.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Callable

if __package__:
    from . import quote_locator as ql
else:                                           # run as the worker script
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(1, str(Path(__file__).resolve().parents[1]))     # quote_locator needs `backend`
    import quote_locator as ql                  # type: ignore[no-redef]
from backend.pipeline.thai_text import gazette_heading          # noqa: E402

VERSION = 1                    # raise when drawing changes: pictures kept on disk are ignored
LOCATE_VERSION = 7             # the same for locating: answers about a quote are worked out again
VIEW_WIDTH = 1100              # pixels: readable at twice the pane's text size, ~100-200 KB
OCR_DPI = 300                  # the resolution the pipeline's own reader uses
SEED = 16                      # letters that must agree before the quote is taken up again
GAP = 3000                     # letters of the page that may stand between two parts of a quote
SCAN_PAGES = 6                 # pages of a scan read for one quote; 2-5 seconds each, then kept
MIN_TEXT = 40                  # fewer letters than this on a page: a picture, not text
STAMPED = 250                  # the same, for a document the pipeline read by OCR: some scans have a
                               # typed header and page number laid over the picture
#: Scripts the light OCR package can read. The rest need an engine that takes gigabytes of
#: memory to load, which is not something to start because someone turned a page.
OCR_ECONOMIES = {"SG", "AU", "MY", "TL", "ID", "CN"}


# ─────────────────────────── locating (pure) ───────────────────────────
def _tight(s: str) -> str:
    """Text without spacing or line-break hyphens: how a PDF breaks its lines is layout."""
    return "".join(c for c in unicodedata.normalize("NFC", s)
                   if not c.isspace() and c not in "\ufffe\u00ad\u200b\ufeff"
                   and unicodedata.category(c) != "Cc")


def _line_key(line: str) -> str:
    return "".join(c for c in _letters(line)[0] if not c.isnumeric())


def _letters(text: str) -> tuple[str, list[int]]:
    """`ql.normalise` without combining marks. A Thai PDF can hold its tone and vowel marks out of
    place ("หนา ๗ ้ ่" for หน้า ๗); the letters are in order all the same."""
    kept, idx = ql.normalise(text)
    at = [k for k, c in enumerate(kept) if unicodedata.category(c)[0] != "M"]
    return "".join(kept[k] for k in at), [idx[k] for k in at]


_NOTE_REF = re.compile(r"\d{1,2}(?=\s?(?:\[|\*\s?\*))")


def _no_refs(text: str) -> tuple[str, list[int]]:
    """`ql.normalise` without the numbers that point to editor's notes ("2[or a child]"). India's
    section pages count the notes per section, its PDFs per page; the law's words are the same."""
    drop = {i for m in _NOTE_REF.finditer(text) for i in range(*m.span())}
    kept, idx = ql.normalise(text)
    at = [k for k, i in enumerate(idx) if i not in drop]
    return "".join(kept[k] for k in at), [idx[k] for k in at]


def _marks(text: str) -> Counter:
    """How often each mark stands in `text`. Without the ring of ำ, which many files lose."""
    return Counter(c for c in ql.normalise(text)[0] if unicodedata.category(c)[0] == "M" and c != "\u0e4d")


# "[40/2020]", "[27/2015; S 73/2021]": the amendment notes Singapore prints beside each subsection.
_NOTE = re.compile(r"^[\[(]?\s*(?:S\s*)?\d+/\d{4}(?:\s*[;,]\s*(?:S\s*)?\d+/\d{4})*\s*[\])]?$")
# "Section 31AA" alone at the head of a page: the running header names a different one each time.
_RUNNING = re.compile(r"^(?:Sections?|Articles?|Parts?|Divisions?|Chapters?|Schedules?)\s+[\w.-]{1,8}$"
                      r"|[—–-]\s*continued$", re.I)
# "1. Subs. by Act 2 of 2013, s. 9, for section 12": the editor's note under the page (India).
_FOOTNOTE = re.compile(r"^\d{1,2}\.\s*(?:Subs|Ins|Omitted|Rep|Added|Clauses?|Sub-sections?|The words?|Certain words)\b"
                       r".*\b(?:Act|ibid|s\.|w\.e\.f|Schedule)", re.I)
_EDGE_LINES = 8
_HAS_MARKS = re.compile(r"[\u0e31-\u0e4e\u0eb1-\u0ecd]")      # Thai, Lao


def _edges(page_text: str) -> set[str]:
    keys = [k for k in map(_line_key, page_text.splitlines()) if k]
    return set(keys[:_EDGE_LINES] + keys[-_EDGE_LINES:])


def _head(page: int, n: int, text: Callable[[int], str]) -> set[str]:
    """The first lines of a page that belong to its printed heading: everything above the last
    line that also stands at the head of the pages around it (left and right pages differ). "Division 4 Establishment of the
    Board" is printed once when the division fits on one page, but "Compilation No. 9" under it
    is on every page, and nothing of the law is printed above that."""
    def top(q):
        return [k for k in map(_line_key, text(q).splitlines()) if k][:_EDGE_LINES]
    around = [set(top(q)) for q in range(max(0, page - 4), min(n, page + 5)) if q != page]
    mine, last = top(page), 0
    foot = {k for k in map(_line_key, text(page).splitlines()[-3:]) if k}      # of a short page
    for i, k in enumerate(mine, 1):
        if k not in foot and len(k) >= 12 and len(around) >= 3 and sum(k in o for o in around) >= max(2, 0.4 * len(around)):
            last = i
    return set(mine[:last])


def _law_lines(gap: str, page: int, n: int, text: Callable[[int], str]) -> list[str]:
    """The lines of `gap` (text of page `page` the quote does not have) that are words of the law:
    not a page number, not a header or footer repeated on the pages around it, not an amendment
    note. A line that repeats in the BODY of the law is kept: it is law, however often it occurs."""
    lines = [ln.strip() for ln in gap.splitlines() if _line_key(ln) or _NOTE.match(ln.strip())]
    lines = [ln for ln in lines if not _NOTE.match(ln) and not gazette_heading(ln)]
    if not lines:
        return []
    note = next((i for i, ln in enumerate(lines) if _FOOTNOTE.match(ln)), None)
    if note is not None and _tight(text(page)).endswith(_tight(gap)):     # down to the page's end
        lines = lines[:note]
    own = _edges(text(page))
    near: set[str] = set()
    for q in range(max(0, page - 4), min(n, page + 5)):
        if q != page:
            near |= _edges(text(q))
    head = _head(page, n, text)
    return [ln for ln in lines
            if not (_line_key(ln) in own and (_line_key(ln) in near or _RUNNING.search(ln)))
            and _line_key(ln) not in head]


def _follow(ns: str, nt: str, start: int, word: set[int] | frozenset = frozenset()) -> list[tuple[int, int]] | None:
    """Read the quote `ns` along the text `nt` from `start`, letter by letter. Where they part,
    the text may have something the quote lacks (a page header, a dropped line): look a little
    further on for the quote's next letters. `word` holds the positions in `nt` where a word
    begins: it settles which of two equal readings is the right one. The ranges of `nt` that make up the WHOLE quote, or
    None when the quote has letters the text does not."""
    out, pos, cur = [], 0, start
    while True:
        k, most = 0, min(len(ns) - pos, len(nt) - cur)
        while k < most and ns[pos:pos + 256] == nt[cur + k:cur + k + 256] and k + 256 <= most:
            k, pos = k + 256, pos + 256
        while k < most and pos < len(ns) and ns[pos] == nt[cur + k]:
            k, pos = k + 1, pos + 1
        end = cur + k
        if pos == len(ns):
            out.append((cur, end))
            return out
        best = None
        # The longest agreement first: a page header can open with the same words as the next line.
        for size in (3 * SEED, SEED, SEED // 2):
            for back in range(0, 4):           # "...sale 1" / "1": a letter matched by chance
                want = ns[pos - back:pos - back + size]
                if back >= k or len(want) < min(size, len(ns) - pos):
                    continue
                hit = nt.find(want, end - back + 1, end + GAP + size)
                if hit < 0:
                    continue
                # The earliest place; then the reading whose two ends fall between words. "…that:
                # A|uthorised Version" took the A of the footer for the "(a)" of the next page.
                rank = (hit + back, (hit not in word) + (end - back not in word), -back)
                if best is None or rank < best[2]:
                    best = (hit, back, rank)
            if best:
                break
        if best is None:
            return None
        out.append((cur, end - best[1]))
        pos, cur = pos - best[1], best[0]


def _by_lines(quote: str, text: str) -> ql.QuoteMatch | None:
    """A long quote with altered words, found line by line, in order. difflib needs up to 30
    seconds to say the same of a 10,000-character section (measured on the September runs)."""
    nt, idx = ql.normalise(text)
    lines = [x for x in (ql.normalise(ln)[0] for ln in quote.splitlines()) if x]
    total = sum(map(len, lines))
    best = None
    for first in [i for i, x in enumerate(lines) if len(x) >= 12][:4]:
        begin = nt.find(lines[first])
        while begin >= 0:
            at, matched = begin, 0
            for x in lines[first:]:
                # A short line ("(a)", "or") is taken only where it is expected next.
                hit = nt.find(x, at, at + (GAP if len(x) >= 12 else 40) + len(x))
                if hit >= 0:
                    at, matched = hit + len(x), matched + len(x)
            score = 2 * matched / (total + at - begin)
            if best is None or score > best[0]:
                best = (score, begin, at)
            begin = nt.find(lines[first], begin + 1)
        if best and best[0] >= ql.FUZZY_MIN:
            break
    if best is None or best[0] < ql.FUZZY_MIN:
        return None
    score, a, b = best
    return ql.QuoteMatch("approximate", idx[a], idx[b - 1] + 1, round(score, 3))


def locate_pages(quote: str, n: int, text: Callable[[int], str], hint: int | None = None,
                 rects: Callable | None = None) -> dict:
    """`_locate`, and for a script with combining marks a second reading by letters alone. The same
    letters in the same order with the same marks are the same words; a file that lost or changed
    a mark is said to differ, but the place is then still the right one."""
    got = _locate(quote, n, text, hint, rects=rects)
    if got["status"] in ("exact", "normalised") or got["left_out"]:
        return got
    if _NOTE_REF.search(quote or ""):
        no_refs = _locate(quote, n, text, hint, _no_refs, rects)
        if no_refs["pieces"]:
            return no_refs
    if not _HAS_MARKS.search(quote or ""):
        return got
    by_letters = _locate(quote, n, text, hint, _letters, rects)
    if by_letters["status"] != "normalised" or by_letters["left_out"]:
        return by_letters if by_letters["left_out"] else got
    said = "\n".join(text(p)[s:e] for p, s, e in by_letters["pieces"])
    if _marks(said) != _marks(quote):
        by_letters.update(status="approximate", score=0.99)
    return by_letters


def _locate(quote: str, n: int, text: Callable[[int], str], hint: int | None,
            norm: Callable = ql.normalise, rects: Callable | None = None) -> dict:
    """Where `quote` sits in a document of `n` pages; `text(i)` is page i's text (0-based).

    `hint` is the page the extracted text places it on: looked at first, which both saves reading
    a 600-page Act and picks the right one when the same words occur more than once.

    {"status", "score", "pieces": [[page, start, end], ...], "left_out": [line, ...]}.
    `pieces` cover the quote's own words only: a page header, or a line of the law the quote
    dropped, is not inside them. `left_out` lists dropped lines of the law; with any, the status
    is "approximate" even though every word of the quote is there.
    """
    ns = norm(quote or "")[0]
    miss = {"status": "not_found", "score": 0.0, "pieces": [], "left_out": []}
    if not ns or not n:
        return miss
    hinted = hint is not None and 0 <= hint < n
    windows = []
    if hinted:
        windows.append(range(max(0, hint - 1), min(n, hint + 3 + len(ns) // 800)))
    windows.append(range(n))

    dropped = None
    for win in windows:
        parts, index = [], []                       # letters of the window; where each came from
        for p in win:
            nt, idx = norm(text(p))
            parts.append(nt)
            index.append((p, idx))
        joined = "".join(parts)
        starts, total, word = [], 0, set()
        for nt, (_p, idx) in zip(parts, index):
            starts.append(total)
            word.update(total + i for i in range(len(idx)) if not i or idx[i] - idx[i - 1] > 1)
            total += len(nt)

        def pieces(a, b):
            out = []
            for st, (p, idx) in zip(starts, index):
                lo, hi = max(a, st) - st, min(b, st + len(idx)) - st
                if hi > lo:
                    out.append([p, idx[lo], idx[hi - 1] + 1])
            return out

        def gaps(a, b):
            """(page, start, end) of the letters [a, b). Brackets and spacing included."""
            out = []
            for st, (p, idx) in zip(starts, index):
                lo, hi = max(a, st) - st, min(b, st + len(idx)) - st
                if hi > lo:
                    s = idx[lo - 1] + 1 if lo else 0
                    # A header's first letters can fall to the quote by chance: when the whole
                    # line is a header, it is judged whole.
                    line, stop = text(p).rfind("\n", 0, s) + 1, text(p).find("\n", s)
                    if (0 < len(ql.normalise(text(p)[line:s])[0]) <= 3
                            and not _law_lines(text(p)[line:stop if stop > 0 else None], p, n, text)):
                        s = line
                    e = idx[hi] if hi < len(idx) else len(text(p))
                    out.append((p, s, e))
            return out

        found = []
        for size in (len(ns), SEED, SEED // 2):
            at = joined.find(ns[:size])
            while at >= 0 and len(found) < 40:
                runs = _follow(ns, joined, at, word)
                if runs:
                    found.append(runs)
                at = joined.find(ns[:size], at + 1)
            if found:
                break
        if not found:
            continue
        near = starts[list(win).index(hint)] if hinted else 0
        # The reading that skips least; between equals, the one nearest the hinted page.
        runs = min(found, key=lambda r: (r[-1][1] - r[0][0], abs(r[0][0] - near) if hinted else r[0][0]))
        got = [q for a, b in runs for q in pieces(a, b)]

        def beside(p, s, ln):
            """`ln` is printed above or below the quote on its page. A PDF can hold its lines in
            another order than it prints them: the next clause's heading before this one's end."""
            on = [r for q in got if q[0] == p for r in rects(*q)]
            at = text(p).find(ln, s)
            mine = rects(p, at, at + len(ln)) if at >= 0 else []
            if not on or not mine:
                return False
            mid = mine[0][1] + mine[0][3] / 2
            return mid < min(r[1] for r in on) or mid > max(r[1] + r[3] for r in on)
        left = []
        for (_, b), (a, _) in zip(runs, runs[1:]):
            holes = gaps(b, a)
            for p, s, e in holes:
                left += [ln for ln in _law_lines(text(p)[s:e], p, n, text)
                         if not (rects and len(holes) == 1 and beside(p, s, ln))]
        if left:
            # Every word is here but lines of the law are missing between them.
            if dropped is None or len(left) < len(dropped["left_out"]):
                span = len(ns) + sum(len(ql.normalise(x)[0]) for x in left)
                dropped = {"status": "approximate", "score": round(min(0.99, 2 * len(ns) / (len(ns) + span)), 3),
                           "pieces": got, "left_out": left}
            break
        said, tight = "".join(_tight(text(p)[s:e]) for p, s, e in got), _tight(quote)
        if norm is not ql.normalise:          # a mark after the last letter belongs to it
            for q in got:
                while q[2] < len(text(q[0])) and unicodedata.category(text(q[0])[q[2]])[0] == "M":
                    q[2] += 1
        status = "exact" if said == tight and norm is ql.normalise else "normalised"
        if status == "normalised" and norm is ql.normalise:     # opening and closing marks are not letters: look beside
            (p0, s0, _e0), (p1, s1, e1) = got[0], got[-1]
            for before in range(0, 4):
                for after in range(0, 4):
                    lead, tail = text(p0)[max(0, s0 - before):s0], text(p1)[e1:e1 + after]
                    if status != "exact" and _tight(lead) + said + _tight(tail) == tight:
                        got[0][1], got[-1][2] = s0 - len(lead), e1 + len(tail)
                        status = "exact"
        return {"status": status, "score": 1.0, "pieces": got, "left_out": []}
    if dropped:
        return dropped
    if norm is not ql.normalise:
        return miss

    best = 0.0                 # words differ: the closest passage
    for win in windows:
        at, pos, parts = [], 0, []
        for p in win:
            at.append((pos, p))
            parts.append(text(p) + "\n")
            pos += len(parts[-1])
        joined = "".join(parts)
        m = (_by_lines(quote, joined) if len(ns) > 600 else None) or ql.locate(quote, joined)
        best = max(best, m.score)
        if m.start is None:
            continue
        got = []
        for (st, p), part in zip(at, parts):
            s, e = max(m.start, st) - st, min(m.end, st + len(part) - 1) - st
            if e > s:
                got.append([p, s, e])
        if got:
            return {"status": "approximate", "score": min(0.99, m.score), "pieces": got, "left_out": []}
    return dict(miss, score=round(best, 3))


# ─────────────────────────── the worker ───────────────────────────
def merge_line(rects: list[tuple]) -> list[tuple]:
    """Join (x0, y0, x1, y1) boxes that sit side by side on one line. PDFium gives one box per
    run of type, which for Chinese is one per character: a thousand boxes, with their edges
    drawn between the letters."""
    out: list[list[float]] = []
    for x0, y0, x1, y1 in rects:
        if x1 <= x0 or y1 <= y0:
            continue
        if out:
            a = out[-1]
            overlap = min(a[3], y1) - max(a[1], y0)
            h = max(a[3] - a[1], y1 - y0)
            if overlap > 0.5 * min(a[3] - a[1], y1 - y0) and -h < x0 - a[2] < 2 * h:
                a[0], a[1], a[2], a[3] = min(a[0], x0), min(a[1], y0), max(a[2], x1), max(a[3], y1)
                continue
        out.append([x0, y0, x1, y1])
    return [tuple(a) for a in out]


class _Doc:
    def __init__(self, path: str):
        import pypdfium2 as pdfium
        self.pdf = pdfium.PdfDocument(path)
        self.n = len(self.pdf)
        self._text: dict[int, str] = {}

    def text(self, i: int) -> str:
        if i not in self._text:
            page = self.pdf[i]
            tp = page.get_textpage()
            s = tp.get_text_range()
            if len(s) != tp.count_chars():      # keep index i of the string == character i
                import pypdfium2.raw as raw
                s = "".join(chr(raw.FPDFText_GetUnicode(tp.raw, k) or 32)
                            for k in range(tp.count_chars()))
            self._text[i] = s
            tp.close()
            page.close()
        return self._text[i]

    def _fractions(self, page, rects) -> list[list[float]]:
        """PDF rectangles as [left, top, width, height] in fractions of the drawn page."""
        bm = page.render(scale=1)
        conv = bm.get_posconv(page)
        out = []
        for l, b, r, t in rects:
            (x0, y0), (x1, y1) = conv.to_bitmap(l, b), conv.to_bitmap(r, t)
            x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
            out.append((x0, y0, x1, y1))
        return [[x0 / bm.width, y0 / bm.height, (x1 - x0) / bm.width, (y1 - y0) / bm.height]
                for x0, y0, x1, y1 in merge_line(out)]

    def rects(self, i: int, start: int, end: int) -> list[list[float]]:
        page = self.pdf[i]
        tp = page.get_textpage()
        k = tp.count_rects(start, end - start)
        return self._fractions(page, [tp.get_rect(j) for j in range(k)])

    def image(self, i: int, target: Path) -> None:
        page = self.pdf[i]
        page.render(scale=VIEW_WIDTH / max(1.0, page.get_width())).to_pil().convert("RGB").save(
            target, "WEBP", quality=82, method=2)


def _ocr_lines(doc: _Doc, i: int, cache: Path) -> list[list]:
    """[[text, left, top, width, height], ...] for one page, read once and kept."""
    f = cache / f"ocr_{i + 1}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        from rapidocr import RapidOCR
    except Exception:  # noqa: BLE001
        from rapidocr_onnxruntime import RapidOCR
    img = doc.pdf[i].render(scale=OCR_DPI / 72).to_numpy()
    out = RapidOCR(intra_op_num_threads=4)(img)
    if isinstance(out, tuple):
        items = [(b, t) for b, t, *_ in (out[0] or [])]
    else:
        items = list(zip(out.boxes if out.boxes is not None else [], out.txts or []))
    h, w = img.shape[:2]
    lines = []
    for box, txt in items:
        xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
        lines.append([txt, min(xs) / w, min(ys) / h, (max(xs) - min(xs)) / w,
                      (max(ys) - min(ys)) / h])
    f.write_text(json.dumps(lines, ensure_ascii=False), encoding="utf-8")
    return lines


def line_rects(lines: list[list], start: int, end: int) -> list[list[float]]:
    """Rectangles for characters [start, end) of "\\n".join(line texts). A line only partly
    inside the quote is cut in proportion to its characters: OCR gives one box per line."""
    out, pos = [], 0
    for txt, x, y, w, h in lines:
        a, b = max(start, pos), min(end, pos + len(txt))
        if b > a and txt:
            out.append([x + w * (a - pos) / len(txt), y, w * (b - a) / len(txt), h])
        pos += len(txt) + 1
    return out


def _per_page(pieces, rects) -> dict[str, list]:
    """{page number: every rectangle on it}; a page often holds several pieces of one quote."""
    out: dict[str, list] = {}
    for p, s, e in pieces:
        out.setdefault(str(p + 1), []).extend(rects(p, s, e))
    return out


def _work(req: dict) -> dict:
    cache = Path(req["cache"])
    doc = _Doc(req["path"])
    ans: dict = {"pages": doc.n}
    if "quote" in req:
        hint = req.get("hint")
        hint = hint - 1 if hint else None
        found = locate_pages(req["quote"], doc.n, doc.text, hint, doc.rects)
        ans.update(found, scanned=False, reader="text")
        look = hint if hint is not None and hint < doc.n else 0
        bare = len(ql.normalise(doc.text(look))[0]) < (STAMPED if req.get("extracted") else MIN_TEXT)
        if found["status"] == "not_found" and bare:
            ans["scanned"] = True
            ans["reader"] = "none"
            if req.get("ocr") and hint is not None and hint < doc.n:
                ans["reader"] = "ocr"
                lines: dict[int, list] = {}

                def text(p):
                    if p not in lines:
                        lines[p] = _ocr_lines(doc, p, cache)
                    return "\n".join(x[0] for x in lines[p])
                got = _locate_scan(req["quote"], hint, doc.n, text, req.get("extracted") or "")
                ans.update(got)
                ans["marks"] = _per_page(got["pieces"], lambda p, s, e: line_rects(lines[p], s, e))
        if "marks" not in ans:
            ans["marks"] = _per_page(ans["pieces"], doc.rects)
        ans["marks"] = {p: r for p, r in ans["marks"].items() if r}
        if ans["pieces"] and not ans["marks"]:       # located in text that has no position
            ans.update(status="not_found", pieces=[])
        ans["open"] = (ans["pieces"][0][0] + 1 if ans["pieces"] else ans.pop("at", look) + 1)
    page = req.get("page") or ans["open"]
    img = cache / f"p{page}.webp"
    if not img.exists() and 1 <= page <= doc.n:
        doc.image(page - 1, img)
    return ans


def _locate_scan(quote: str, page: int, n: int, text, extracted: str = "") -> dict:
    """Locate in a scan, reading at most `SCAN_PAGES` pages.

    The page a row names can be several out: scans stored before 2026-12 carry no page marks, and
    the number was estimated (measured: up to 7 pages on a 110-page Malaysian code). The
    extracted text settles it. It was read from the same pages, so the first page read here says
    where in that text we are, and how far it is to the quote.
    """
    ns, whole = ql.normalise(quote)[0], ql.normalise(extracted)[0]
    target = whole.find(ns)
    read: set[int] = set()

    def letters(p):
        read.add(p)
        return ql.normalise(text(p))[0]

    def begins(p) -> int | None:
        """Where page p's text begins in the extracted text."""
        t = letters(p)
        for k in range(0, max(1, len(t) - 40), max(1, len(t) // 12)):
            if whole.count(t[k:k + 40]) == 1:
                return whole.find(t[k:k + 40]) - k
        return None

    if target >= 0:
        mean, p = max(1, len(whole) / n), page
        while len(read) < SCAN_PAGES - 1:
            at = begins(p)
            if at is None:
                break
            size = len(letters(p))
            if at - 8 <= target < at + size:
                last = p
                while at + size < target + len(ns) and last + 1 < n and len(read) < SCAN_PAGES:
                    last += 1
                    size += len(letters(last))
                got = locate_pages(quote, last - p + 1, lambda i: text(p + i), 0)
                got["pieces"] = [[p + q, s, e] for q, s, e in got["pieces"]]
                got["at"] = p              # a quote too long to be read whole still opens here
                got["too_long"] = not got["pieces"] and at + size < target + len(ns)
                return got
            far = (target - at) / mean if target < at else (target - at - size) / mean
            q = min(n - 1, max(0, p + (min(-1, round(far)) if target < at else max(1, round(far)))))
            if q in read:
                break
            p = q
    # No text to steer by: the page named, the one before it and the one after.
    lo, hi = max(0, page - 1), min(n, page + 2)
    if len(read | set(range(lo, hi))) > SCAN_PAGES:
        return {"status": "not_found", "score": 0.0, "pieces": [], "left_out": []}
    got = locate_pages(quote, hi - lo, lambda i: text(lo + i), page - lo)
    got["pieces"] = [[lo + q, s, e] for q, s, e in got["pieces"]]
    return got


# ─────────────────────────── the dashboard's side ───────────────────────────
def _cache_for(path: str) -> Path:
    from backend.config import settings
    st = Path(path).stat()
    key = hashlib.sha256(f"{Path(path).name}|{st.st_size}|v{VERSION}".encode()).hexdigest()[:16]
    d = settings.cache_path / "_page_view" / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ask(req: dict, timeout: int = 150) -> dict:
    """Run the worker once. Raises RuntimeError with a short reason."""
    env = dict(os.environ, OMP_NUM_THREADS="4", PYTHONIOENCODING="utf-8")
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    try:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve())],
                           input=json.dumps(req).encode("utf-8"), capture_output=True,
                           timeout=timeout, env=env, creationflags=flags)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("it took too long to open") from e
    if r.returncode != 0:
        last = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no reason given"]
        raise RuntimeError(last[0][:200])
    return json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])


def open_at_quote(path: str, quote: str, hint: int | None = None, economy: str = "",
                  extracted: str = "") -> dict:
    """Where the quote is in this PDF, with its first page already drawn. `extracted` is the text
    of a SCAN as the pipeline read it; it only steers which pages to read, never what is marked."""
    cache = _cache_for(path)
    q = hashlib.sha256(f"{LOCATE_VERSION}|{hint}|{quote}".encode("utf-8", "ignore")).hexdigest()[:16]
    f = cache / f"q_{q}.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            pass
    ans = _ask({"path": str(path), "quote": quote, "hint": hint, "cache": str(cache),
                "ocr": economy in OCR_ECONOMIES, "extracted": extracted})
    fd, tmp = tempfile.mkstemp(dir=cache)
    with os.fdopen(fd, "w", encoding="utf-8") as h:
        json.dump(ans, h)
    os.replace(tmp, f)
    return ans


def page_image(path: str, page: int) -> bytes:
    cache = _cache_for(path)
    img = cache / f"p{page}.webp"
    if not img.exists():
        _ask({"path": str(path), "page": page, "cache": str(cache)})
    return img.read_bytes()


if __name__ == "__main__":
    print(json.dumps(_work(json.loads(sys.stdin.buffer.read().decode("utf-8")))))
