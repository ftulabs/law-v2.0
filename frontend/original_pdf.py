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
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Callable

if __package__:
    from . import quote_locator as ql
else:                                           # run as the worker script
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import quote_locator as ql                  # type: ignore[no-redef]

VERSION = 1                    # raise when locating or drawing changes: old answers are ignored
VIEW_WIDTH = 1100              # pixels: readable at twice the pane's text size, ~100-200 KB
OCR_DPI = 300                  # the resolution the pipeline's own reader uses
MIN_PIECE = 24                 # letters a page must hold before it counts as part of the quote
EDGE = 400                     # letters of header or footer allowed at a page break
MIN_TEXT = 40                  # fewer letters than this on a page: a picture, not text
#: Scripts the light OCR package can read. The rest need an engine that takes gigabytes of
#: memory to load, which is not something to start because someone turned a page.
OCR_ECONOMIES = {"SG", "AU", "MY", "TL", "ID", "CN"}


# ─────────────────────────── locating (pure) ───────────────────────────
def _tight(s: str) -> str:
    """Text without spacing or line-break hyphens: how a PDF breaks its lines is layout."""
    return "".join(c for c in unicodedata.normalize("NFC", s)
                   if not c.isspace() and c not in "\ufffe\u00ad\u200b\ufeff"
                   and unicodedata.category(c) != "Cc")


def _longest_prefix(ns: str, nt: str) -> int:
    """How many leading characters of `ns` occur together somewhere in `nt`."""
    lo, hi = 0, min(len(ns), len(nt))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if ns[:mid] in nt:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _line_key(line: str) -> str:
    return "".join(c for c in ql.normalise(line)[0] if not c.isnumeric())


def _is_furniture(gap: str, page: int, n: int, text: Callable[[int], str]) -> bool:
    """True when every line of `gap` is a page number or a header/footer repeated nearby."""
    lines = [k for k in map(_line_key, gap.splitlines()) if k]
    if not lines:
        return True
    near: set[str] = set()
    for q in range(max(0, page - 4), min(n, page + 5)):
        if q == page:
            continue
        ls = [k for k in map(_line_key, text(q).splitlines()) if k]
        near.update(ls[:6] + ls[-6:])
    return all(k in near for k in lines)


def _across(ns: str, first: int, n: int, text) -> tuple[list[tuple[int, int, int]], bool] | None:
    """The quote starting at the foot of page `first` and going on at the head of the next.
    ([(page, start, end)], was everything skipped a header or footer) or None."""
    out: list[tuple[int, int, int]] = []
    clean = True
    rest, p = ns, first
    while rest and p < n:
        nt, idx = ql.normalise(text(p))
        whole = nt.find(rest)
        k = len(rest) if whole >= 0 else _longest_prefix(rest, nt)
        if k < min(MIN_PIECE, len(rest)):
            return None
        done = whole >= 0
        if not done and p + 1 < n:
            # The match can run a letter or two into the footer by chance ("...sale 1" / "1").
            follow = ql.normalise(text(p + 1))[0]
            for back in range(0, 4):
                tail = rest[k - back:]
                if k - back >= MIN_PIECE and tail[:MIN_PIECE] in follow:
                    k -= back
                    break
        # the last place it occurs is the one nearest the page break
        at = whole if done else nt.rfind(rest[:k])
        s, e = idx[at], idx[at + k - 1] + 1
        if not done and len(nt) - (at + k) > EDGE:
            return None
        if not done:
            clean = clean and _is_furniture(text(p)[e:], p, n, text)
        if out:
            if at > EDGE:
                return None
            clean = clean and _is_furniture(text(p)[:s], p, n, text)
        out.append((p, s, e))
        rest = rest[k:]
        p += 1
    return (out, clean) if not rest else None


def locate_pages(quote: str, n: int, text: Callable[[int], str], hint: int | None = None) -> dict:
    """Where `quote` sits in a document of `n` pages; `text(i)` is page i's text (0-based).

    `hint` is the page the extracted text places it on: looked at first, which both saves reading
    a 600-page Act and picks the right one when the same words occur more than once.
    Returns {"status", "score", "pieces": [[page, start, end], ...], "break": bool}.
    """
    ns = ql.normalise(quote or "")[0]
    miss = {"status": "not_found", "score": 0.0, "pieces": [], "break": False}
    if not ns or not n:
        return miss
    hinted = hint is not None and 0 <= hint < n
    near = [p for p in (hint, hint - 1, hint + 1) if 0 <= p < n] if hinted else []
    every = near + [p for p in range(n) if p not in near]

    def answer(pieces, status=None, score=1.0):
        if status is None:
            got = "".join(_tight(text(p)[s:e]) for p, s, e in pieces)
            status = "exact" if got == _tight(quote) else "normalised"
            # A closing full stop or bracket is not a letter, so it falls outside the range.
            if status == "normalised":
                p, s, e = pieces[-1]
                line = text(p)
                for extra in range(1, 4):
                    if got + _tight(line[e:e + extra]) == _tight(quote):
                        pieces[-1] = (p, s, e + extra)
                        status = "exact"
                        break
        return {"status": status, "score": round(score, 3),
                "pieces": [list(x) for x in pieces], "break": len({x[0] for x in pieces}) > 1}

    unverified = None
    for group in ((near, every) if near else (every,)):
        for p in group:
            nt, idx = ql.normalise(text(p))
            at = nt.find(ns)
            if at >= 0:
                return answer([(p, idx[at], idx[at + len(ns) - 1] + 1)])
        if len(ns) > MIN_PIECE:
            for p in group:
                hit = _across(ns, p, n, text)
                if hit and len(hit[0]) > 1:
                    if hit[1]:
                        return answer(hit[0])
                    unverified = unverified or hit[0]
    if unverified:        # all the words, but with text between them that is not a page header
        kept = sum(len(ql.normalise(text(p)[s:e])[0]) for p, s, e in unverified)
        return answer(unverified, "approximate", min(0.99, kept / len(ns)))

    # Closest passage: the hinted pages first, then the whole document.
    best = 0.0
    windows = []
    if hinted:
        windows.append(range(max(0, hint - 1), min(n, hint + 3)))
    windows.append(range(n))
    for win in windows:
        parts, starts, pos = [], [], 0
        for p in win:
            starts.append((pos, p))
            parts.append(text(p) + "\n")
            pos += len(parts[-1])
        m = ql.locate(quote, "".join(parts))
        best = max(best, m.score)
        if m.start is None:
            continue
        pieces = []
        for (at, p), part in zip(starts, parts):
            s, e = max(m.start, at) - at, min(m.end, at + len(part) - 1) - at
            if e > s:
                pieces.append((p, s, e))
        if pieces:
            return answer(pieces, "approximate", min(m.score, 0.99))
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


def _work(req: dict) -> dict:
    cache = Path(req["cache"])
    doc = _Doc(req["path"])
    ans: dict = {"pages": doc.n}
    if "quote" in req:
        hint = req.get("hint")
        hint = hint - 1 if hint else None
        found = locate_pages(req["quote"], doc.n, doc.text, hint)
        ans.update(found, scanned=False, reader="text")
        look = hint if hint is not None and hint < doc.n else 0
        bare = len(ql.normalise(doc.text(look))[0]) < MIN_TEXT
        if found["status"] == "not_found" and bare:
            ans["scanned"] = True
            ans["reader"] = "none"
            if req.get("ocr") and hint is not None and hint < doc.n:
                ans["reader"] = "ocr"
                lines = {p: _ocr_lines(doc, p, cache) for p in [hint]}

                def text(p):
                    if p not in lines:
                        lines[p] = _ocr_lines(doc, p, cache)
                    return "\n".join(x[0] for x in lines[p])
                # One page, plus the next only when the quote reaches the foot of this one.
                got = _locate_scan(req["quote"], hint, doc.n, text)
                ans.update(got)
                ans["marks"] = {str(p + 1): line_rects(lines[p], s, e)
                                for p, s, e in got["pieces"]}
        if "marks" not in ans:
            ans["marks"] = {str(p + 1): doc.rects(p, s, e) for p, s, e in ans["pieces"]}
        ans["marks"] = {p: r for p, r in ans["marks"].items() if r}
        if ans["pieces"] and not ans["marks"]:       # located in text that has no position
            ans.update(status="not_found", pieces=[])
        ans["open"] = (ans["pieces"][0][0] + 1 if ans["pieces"] else look + 1)
    page = req.get("page") or ans["open"]
    img = cache / f"p{page}.webp"
    if not img.exists() and 1 <= page <= doc.n:
        doc.image(page - 1, img)
    return ans


def _locate_scan(quote: str, page: int, n: int, text) -> dict:
    """Locate on one OCR'd page; look at the next page only if the quote runs off this one."""
    one = locate_pages(quote, 1, lambda _i: text(page), 0)
    if one["status"] in ("exact", "normalised"):
        one["pieces"] = [[page, s, e] for _p, s, e in one["pieces"]]
        return one
    ns, nt = ql.normalise(quote)[0], ql.normalise(text(page))[0]
    if page + 1 < n and _longest_prefix(ns, nt) >= MIN_PIECE:
        two = locate_pages(quote, 2, lambda i: text(page + i), 0)
        if two["status"] != "not_found":
            two["pieces"] = [[page + p, s, e] for p, s, e in two["pieces"]]
            return two
    one["pieces"] = [[page, s, e] for _p, s, e in one["pieces"]]
    return one


# ─────────────────────────── the dashboard's side ───────────────────────────
def _cache_for(path: str) -> Path:
    from backend.config import settings
    st = Path(path).stat()
    key = hashlib.sha256(f"{Path(path).name}|{st.st_size}|v{VERSION}".encode()).hexdigest()[:16]
    d = settings.cache_path / "_page_view" / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ask(req: dict, timeout: int = 90) -> dict:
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


def open_at_quote(path: str, quote: str, hint: int | None = None, economy: str = "") -> dict:
    """Where the quote is in this PDF, with its first page already drawn."""
    cache = _cache_for(path)
    q = hashlib.sha256(f"{hint}|{quote}".encode("utf-8", "ignore")).hexdigest()[:16]
    f = cache / f"q_{q}.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            pass
    ans = _ask({"path": str(path), "quote": quote, "hint": hint, "cache": str(cache),
                "ocr": economy in OCR_ECONOMIES})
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
