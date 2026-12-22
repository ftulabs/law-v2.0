"""Find a result's quoted passage inside the law's own text.

The researcher presses "Check the quote" to compare a result's verbatim snippet with the law it
claims to quote. The locator does that comparison, and is honest about how close it got:

  exact        the snippet occurs character for character
  normalised   it occurs once spacing, punctuation, quote marks, letter case and full-width
               forms are ignored. Still the same words in the same order, so the UI reports it
               as found, with a note that the spacing or punctuation differs
  approximate  no exact occurrence; the best-matching passage is highlighted and the UI SAYS
               it is approximate. Never presented as a location of the quote itself
  not_found    nothing in the document matches above `FUZZY_MIN`. That is itself a finding:
               the result quotes something the stored document does not contain

No step assumes words are separated by spaces. Chinese, Thai and Lao write without them, so
every comparison works on characters: normalisation keeps letters, digits and combining marks
(Thai vowel and tone marks are combining marks, so they survive) and drops everything else,
and the fuzzy search seeds on character n-grams rather than words.

Pure functions, no Streamlit — tested in `tests/test_quote_locator.py`.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

# Below this agreement the "closest passage" is no longer evidence of anything. Measured, not
# guessed: at 0.60 an INVENTED sentence about local storage "matched" PIPL art. 40 at 0.62,
# because a data-protection law shares that much vocabulary with any sentence about personal
# data; the genuine near-misses in the 2026-09-30 runs (Australian sections whose quote drops a
# line such as "and") all score 0.87-0.98.
FUZZY_MIN = 0.75

from backend.pipeline.thai_text import _PRIVATE as _THAI_PRIVATE   # noqa: E402

PAGE_MARK = "\x0c"                        # ocr._join_pages: "\x0c<page>\x0c" before each page
_PAGE_RE = re.compile(r"\x0c(\d+)\x0c\n?")


@dataclass(frozen=True)
class QuoteMatch:
    status: str                  # "exact" | "normalised" | "approximate" | "not_found"
    start: int | None = None     # offsets into the text that was searched
    end: int | None = None
    score: float = 0.0           # agreement between quote and passage, 0..1 (difflib-ratio style)
    occurrences: int = 0         # exact/normalised: how many times the snippet occurs

    @property
    def found(self) -> bool:
        return self.status in ("exact", "normalised")


# ─────────────────────────── text preparation ───────────────────────────
def prepare_text(raw: str) -> tuple[str, list[tuple[int, int]]]:
    """Remove the extractor's page sentinels and return (text, [(offset, page), ...]).

    The sentinel is a control character; left in, it renders as a box and splits a quote that
    runs across a page break. Its page number is kept as an offset so the pane can still say
    which page the quote is on.
    """
    raw = (raw or "").replace("\x1e", "")      # the extractor's heading mark, another control char
    out: list[str] = []
    pages: list[tuple[int, int]] = []
    pos = 0
    length = 0
    for m in _PAGE_RE.finditer(raw):
        chunk = raw[pos:m.start()]
        out.append(chunk)
        length += len(chunk)
        pages.append((length, int(m.group(1))))
        pos = m.end()
    tail = raw[pos:].replace(PAGE_MARK, "")
    out.append(tail)
    return "".join(out), pages


def page_at(pages: list[tuple[int, int]], offset: int | None) -> int | None:
    if offset is None or not pages:
        return None
    current = None
    for start, page in pages:
        if start <= offset:
            current = page
        else:
            break
    return current


# ─────────────────────────── normalisation ───────────────────────────
def _keep(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat[0] in ("L", "N", "M")


def normalise(text: str) -> tuple[str, list[int]]:
    """Comparison form of `text`, plus the index in `text` each kept character came from.

    NFKC folds full-width digits and Latin (１２ → 12), compatibility forms and ligatures;
    casefold handles Cyrillic and Latin case. Native digits become 0-9 (๒๕๖๒ → 2562): law.go.th
    prints Thai digits on the page and answers with Arabic ones from its API. Punctuation, symbols, spacing and control
    characters are dropped, which also absorbs curly vs straight quotes, dashes, Chinese
    full-width punctuation and Markdown marks left by the text extractor.
    """
    return _normalise_cached(text or "")


@lru_cache(maxsize=6)
def _normalise_cached(text: str) -> tuple[str, list[int]]:
    # Cached because one document is searched once per row that cites it (dozens on an Act),
    # and a statute runs to a million characters. Callers must not mutate the returned list.
    chars: list[str] = []
    index: list[int] = []
    add_c, add_i = chars.append, index.append
    for i, ch in enumerate(text):
        if ch < "\x80":                          # ASCII fast path: most of a Latin statute
            if ch.isalnum():
                add_c(ch.lower())
                add_i(i)
            continue
        if ch == "\u0e32" and i > 1 and text[i - 1] in " \u00a0" and "\u0e01" <= text[i - 2] <= "\u0e4b":
            add_c("\u0e4d")                      # "ก าหนด": the file lost the ring of ำ (thai_text)
            add_i(i)
        for f in unicodedata.normalize("NFKC", _THAI_PRIVATE.get(ord(ch), ch)).casefold():
            if _keep(f):
                add_c(str(unicodedata.decimal(f)) if f.isdecimal() else f)
                add_i(i)
    return "".join(chars), index


def _span(index: list[int], a: int, b: int) -> tuple[int, int]:
    """Normalised [a, b) back to an original [start, end)."""
    return index[a], index[b - 1] + 1


# ─────────────────────────── the locator ───────────────────────────
def locate(snippet: str, text: str) -> QuoteMatch:
    """Where `snippet` sits in `text`, and how confidently."""
    snip = (snippet or "").strip()
    if not snip or not text:
        return QuoteMatch("not_found")

    # 1. exact
    at = text.find(snip)
    if at >= 0:
        return QuoteMatch("exact", at, at + len(snip), 1.0, text.count(snip))

    # 2. normalised
    nt, ti = normalise(text)
    ns, _ = normalise(snip)
    if not ns or not nt:
        return QuoteMatch("not_found")
    at = nt.find(ns)
    if at >= 0:
        s, e = _span(ti, at, at + len(ns))
        return QuoteMatch("normalised", s, e, 1.0, nt.count(ns))

    # 3. fuzzy — only for snippets long enough that a partial match means something
    if len(ns) < 12:
        return QuoteMatch("not_found")
    best = _fuzzy(ns, nt)
    if best is None:
        return QuoteMatch("not_found")
    score, a, b = best
    if score < FUZZY_MIN:
        return QuoteMatch("not_found", score=round(score, 3))
    s, e = _span(ti, a, b)
    return QuoteMatch("approximate", s, e, round(score, 3), 0)


def _fuzzy(ns: str, nt: str) -> tuple[float, int, int] | None:
    """Best (score, start, end) for `ns` inside `nt`, both normalised.

    Character n-grams of the snippet vote for where it would start in the text; the few
    best-voted regions are then aligned with difflib. Seeding keeps this linear in practice on
    a million-character statute, where aligning against the whole text would not finish.
    """
    # Longer seeds for longer quotes: in a normalised English statute a 4-character seed such
    # as "tion" occurs thousands of times and votes everywhere.
    q = 3 if len(ns) < 24 else 5 if len(ns) < 120 else 8
    stride = max(1, len(ns) // 80)
    bucket = max(16, len(ns) // 4)
    seeds = [(off, ns[off:off + q]) for off in range(0, len(ns) - q + 1, stride)]
    counts = {g: nt.count(g) for _, g in seeds}
    present = [c for c in counts.values() if c]
    if not present:
        return None
    limit = max(300, min(present))        # a text where EVERY seed is common still gets a vote
    votes: dict[int, int] = {}
    for off, gram in seeds:
        # A seed that occurs too often is SKIPPED, not truncated: taking its first N hits
        # would let only the front of the document vote, and an Act's table of contents
        # repeats every section title there (measured: Australia's Privacy Act 1988, where the
        # truncated vote put an APP 11 quote in the contents and missed the section itself).
        if not counts[gram] or counts[gram] > limit:
            continue
        pos = nt.find(gram)
        hits = 0
        while pos >= 0:
            b = max(0, pos - off) // bucket
            votes[b] = votes.get(b, 0) + 1
            hits += 1
            pos = nt.find(gram, pos + 1)
    if not votes:
        return None

    # Align only the regions that drew real support: alignment is the expensive step (a
    # 2,700-character Australian section took ~0.7 s per region), and a region with under half
    # the leader's votes has never been the answer on the invented cases in the tests.
    ranked = sorted(votes.items(), key=lambda kv: -kv[1])
    top = ranked[0][1]
    best: tuple[float, int, int] | None = None
    for b, n in ranked[:3]:
        if n < top / 2:
            break
        lo = max(0, b * bucket - len(ns) // 2)
        hi = min(len(nt), b * bucket + bucket + len(ns) + len(ns) // 2)
        window = nt[lo:hi]
        sm = SequenceMatcher(None, ns, window, autojunk=False)
        blocks = [blk for blk in sm.get_matching_blocks() if blk.size >= 3]
        if not blocks:
            continue
        matched = sum(blk.size for blk in blocks)
        start = lo + blocks[0].b
        end = lo + blocks[-1].b + blocks[-1].size
        # Agreement over BOTH sides (difflib's ratio): characters the quote lacks count against
        # it as much as characters it adds, so a quote that silently drops a word never scores
        # a perfect 1.0 while being reported as "not word for word".
        score = 2 * matched / (len(ns) + (end - start))
        if best is None or score > best[0]:
            best = (score, start, end)
    return best


# ─────────────────────────── the heading above the quote ───────────────────────────
def heading_before(text: str, start: int | None, label: str, reach: int = 20000) -> tuple[int, int] | None:
    """Offsets of the provision heading (`label`, e.g. "第十五条" or "Section 26") nearest
    above `start`, or None. Matched in normalised form, so "Section 26" finds "SECTION 26."."""
    if start is None or not label or not text:
        return None
    lo = max(0, start - reach)
    region = text[lo:start]
    nr, ri = normalise(region)
    nl, _ = normalise(label)
    if not nl or not nr:
        return None
    at = nr.rfind(nl)
    if at < 0:
        return None
    s, e = _span(ri, at, at + len(nl))
    return lo + s, lo + e


# ─────────────────────────── what the pane draws ───────────────────────────
def segments(text: str, match: QuoteMatch, heading: tuple[int, int] | None = None,
             window: int | None = 25000) -> dict:
    """Cut `text` into the pieces the pane renders: plain ("t"), the heading ("h") and the
    highlighted passage ("m"), keeping at most `window` characters either side of the
    highlight (cut at a line break). `window=None` returns the whole document."""
    n = len(text)
    if match.start is None:
        lo, hi = 0, (n if window is None else min(n, 2 * window))
    elif window is None:
        lo, hi = 0, n
    else:
        lo = max(0, match.start - window)
        hi = min(n, match.end + window)
    if lo > 0:
        nl = text.find("\n", lo)
        if 0 <= nl < (match.start if match.start is not None else hi):
            lo = nl + 1
    if hi < n:
        nl = text.rfind("\n", match.end if match.end is not None else lo, hi)
        if nl > 0:
            hi = nl

    cuts: list[tuple[int, int, str]] = []
    if heading and lo <= heading[0] and heading[1] <= (match.start if match.start is not None else hi):
        cuts.append((heading[0], heading[1], "h"))
    if match.start is not None:
        cuts.append((match.start, match.end, "m"))

    out: list[dict] = []
    pos = lo
    for s, e, kind in cuts:
        if s > pos:
            out.append({"k": "t", "t": text[pos:s]})
        out.append({"k": kind, "t": text[s:e]})
        pos = e
    if hi > pos:
        out.append({"k": "t", "t": text[pos:hi]})
    return {"segments": out, "cut_before": lo > 0, "cut_after": hi < n, "length": n}
