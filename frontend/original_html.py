"""The quote on the published web page: a safe copy of the page with the passage marked.

The stored page is somebody else's HTML, so nothing in it is trusted. `build` keeps an ALLOW-list
of tags and attributes and rebuilds the page from those; scripts, frames, forms, event handlers,
links and every address that would load something are gone before the browser sees it. Two more
barriers stand behind that one: a Content-Security-Policy in the page that forbids loading or
running anything, and the frame it is shown in, which has no permission to run scripts
(components/sourcecheck/index.html).

What is lost, and said in the pane: the site's own style sheets and pictures, because fetching
them would be a request to the site for every page a reviewer opens.
"""
from __future__ import annotations

import html as _html
import re
from urllib.parse import quote as _pct

from bs4 import BeautifulSoup, Comment, NavigableString
from bs4.element import PreformattedString

from backend.pipeline import page_frame

from . import quote_locator as ql
from .original_pdf import _tight

# Removed with everything inside them.
DROP = {"script", "style", "noscript", "iframe", "frame", "frameset", "object", "embed", "applet",
        "input", "button", "select", "textarea", "option", "link", "meta", "base", "head",
        "template", "svg", "math", "canvas", "audio", "video", "source", "track", "picture",
        "img", "map", "area", "portal", "dialog", "title"}
KEEP = {"div", "p", "span", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "table",
        "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup", "col", "ul", "ol", "li",
        "dl", "dt", "dd", "b", "strong", "i", "em", "u", "s", "sub", "sup", "small", "big", "center",
        "blockquote", "pre", "code", "section", "article", "main", "header", "footer", "nav",
        "aside", "address", "a", "font", "ins", "del", "ruby", "rt", "rp", "abbr", "cite", "q"}
ATTRS = {"colspan", "rowspan", "align", "valign", "lang", "dir", "start", "type", "value"}
# Inline styles kept by property, never by value alone: nothing here can name an address.
CSS_OK = {"text-align", "font-weight", "font-style", "text-decoration", "text-indent",
          "vertical-align", "margin-left", "padding-left"}
_CSS_VALUE = re.compile(r"^[\w\s.%#-]{1,60}$")
BLOCK = {"p", "div", "td", "th", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr",
         "table", "dt", "dd", "section", "article", "blockquote", "pre"}
MAX_CHARS = 4_000_000

CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
PAGE_CSS = """
html{background:#fff}
body{margin:0;padding:14px 18px;color:#1c1917;background:#fff;font:15px/1.75 Inter,-apple-system,
'Segoe UI',Roboto,sans-serif;overflow-wrap:anywhere}
table{border-collapse:collapse;max-width:100%} td,th{padding:2px 6px;vertical-align:top}
pre{white-space:pre-wrap} a{color:inherit;text-decoration:none}
mark{background:#fde047;color:#1c1917;box-shadow:0 0 0 2px #a16207;border-radius:2px}
mark.approx{box-shadow:none;outline:2px dashed #a16207;outline-offset:1px}
"""


def sanitise(raw: str) -> BeautifulSoup:
    """The page rebuilt from allowed tags and attributes only."""
    # Not lxml: gov.cn closes </html> before the article, and lxml stops reading there (ocr._soup
    # records the same trap). Browsers read on, and so does html.parser.
    soup = BeautifulSoup(raw, "html.parser")
    for node in soup.find_all(string=lambda s: isinstance(s, (Comment, PreformattedString))):
        node.extract()
    for tag in list(soup.find_all(True)):
        if tag.decomposed:
            continue
        if tag.name in DROP:
            tag.decompose()
        elif tag.name not in KEEP:
            tag.unwrap()
        else:
            style = tag.attrs.get("style")
            tag.attrs = {k: v for k, v in tag.attrs.items()
                         if k in ATTRS and isinstance(v, str) and re.fullmatch(r"[\w\s%.-]{1,40}", v)}
            css = []
            for part in (style or "").split(";"):
                k, _, v = part.partition(":")
                if k.strip().lower() in CSS_OK and _CSS_VALUE.match(v.strip()):
                    css.append(f"{k.strip().lower()}:{v.strip()}")
            if css:
                tag.attrs["style"] = ";".join(css)
    return soup


def _nodes(soup) -> tuple[str, list[tuple[int, NavigableString]]]:
    """All the text, and where each text node starts in it. A line break stands between blocks,
    so the last word of one cell does not run into the first of the next."""
    parts, at, pos = [], [], 0
    for el in soup.descendants:
        if isinstance(el, NavigableString):
            at.append((pos, el))
            parts.append(str(el))
            pos += len(el)
        elif el.name in BLOCK:
            parts.append("\n")
            pos += 1
    return "".join(parts), at


def build(raw: str, quote: str) -> dict:
    """{"status", "score", "html", "occurrences"}. `html` is a whole document for a frame."""
    if len(raw) > MAX_CHARS:
        return {"status": "too_large", "score": 0.0, "html": "", "occurrences": 0, "letters": 0}
    soup = sanitise(raw)
    text, at = _nodes(soup)
    m = ql.locate(quote, text)
    status = m.status
    if m.found:
        want = _tight(quote)
        got = _tight(text[m.start:m.end])
        extra = next((k for k in range(0, 4) if got + _tight(text[m.end:m.end + k]) == want), None)
        status = "exact" if extra is not None else "normalised"
    first = True
    if m.start is not None:
        for pos, node in at:
            s, e = max(m.start - pos, 0), min(m.end - pos, len(node))
            if e <= s or not str(node)[s:e].strip():
                continue
            t = str(node)
            mk = soup.new_tag("mark")
            mk.string = t[s:e]
            if status == "approximate":
                mk["class"] = "approx"
            if first:
                mk["id"] = "quote"
                first = False
            node.replace_with(NavigableString(t[:s]), mk, NavigableString(t[e:]))
        if first:
            status = "not_found"
    # The WHOLE tree, not soup.body: on gov.cn the article stands after </html>. <html> and <body>
    # are not in KEEP, so they are already unwrapped.
    body = soup.decode(formatter="minimal")
    if status != "not_found" and 'id="quote"' not in body:      # never claim a mark not drawn
        status = "not_found"
    doc = (f'<!DOCTYPE html><html><head><meta charset="utf-8">'
           f'<meta http-equiv="Content-Security-Policy" content="{_html.escape(CSP)}">'
           f"<style>{PAGE_CSS}</style></head><body>{body}</body></html>")
    return {"status": status, "score": m.score, "html": doc, "occurrences": m.occurrences,
            "letters": len(ql.normalise(text)[0])}


# ─────────────────────────── the link to the live page ───────────────────────────
_NO_SPACES = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")
#: Where a script without spaces may be cut. Not a colon between digits: that is a clock.
_CLAUSE = re.compile(r"[，。；：、,;]|(?<!\d):|:(?!\d)")
#: Lines the site prints, not the law: a build stamp, "set as home page", "add to favourites".
_SITE_LINE = re.compile(r"publishdate|设为首页|加入收藏|^\W*\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?\W*\d{1,2}:\d{2}", re.I)


def _ends(line: str, last: bool) -> str:
    """The first (or last) few words of a line; for scripts without spaces, a clause."""
    line = " ".join(line.split())
    if _NO_SPACES.search(line):
        parts = [p.strip() for p in _CLAUSE.split(line) if len(p.strip()) >= 4]
        return (parts[-1] if last else parts[0]) if parts else line
    words = line.split(" ")
    return " ".join(words[-6:] if last else words[:6])


def _cuts(line: str, last: bool) -> list[str]:
    """The openings (or endings) of a line, shortest first, each cut between words or, where words
    are not separated, at punctuation. The browser matches whole words, so a cut inside one
    finds nothing. A punctuation mark is left outside: sites swap full and half width."""
    marks = _CLAUSE if _NO_SPACES.search(line) else re.compile(" ")
    if last:
        at = [m.end() for m in marks.finditer(line)][::-1]
        out = [line[k:].strip() for k in (at if marks is _CLAUSE else at[5:])]
    else:
        at = [m.start() for m in marks.finditer(line)]
        out = [line[:k].strip() for k in (at if marks is _CLAUSE else at[5:])]
    return [x for x in out if len(x) >= 4] + [line.strip()]


def _page_lines(page_text: str) -> str:
    return "\n".join(x for x in (" ".join(ln.split()) for ln in page_text.splitlines()) if x)


def _precise(quote: str, page: str) -> list[str] | None:
    """[prefix, start, end, suffix] whose FIRST match in the page is the quote itself, or None when
    the quote is not in the page or nothing short of the whole page tells it apart."""
    m = ql.locate(quote, page)
    if not m.found:
        return None
    low = page.casefold()
    if len(low) != len(page):                  # a letter that folds to two: offsets would drift
        low = page
    a, b = m.start, m.end
    while a and page[a - 1] not in "\n \u3000" and not _CLAUSE.match(page[a - 1]):
        a -= 1                                 # "(1) A keeper": the mark belongs to its line
    def line_end(k):
        k = page.find("\n", k)
        return len(page) if k < 0 else k

    first = page[a:min(b, line_end(a))]
    last = page[max(a, page.rfind("\n", 0, b) + 1):b]
    single = first == last and len(first) <= 60

    def find(prefix, start, at=0):
        """Where the browser starts to mark: the first `start` that follows `prefix`."""
        while True:
            at = low.find(start.casefold(), at)
            if at < 0 or not prefix or low[max(0, at - 400):at].rstrip().endswith(prefix.casefold()):
                return at
            at += 1

    # The words around the quote, up to 200 characters: what is left of its own line, else the line before or after.
    before = page[:a].rstrip().rsplit("\n", 1)[-1].strip()[-200:]
    after = page[b:line_end(b)].strip(" .;:，。；：") or page[line_end(b) + 1:].split("\n", 1)[0].strip()
    openings = [first] if single else _cuts(first, False)
    pick = next((("", s) for s in openings if find("", s) == a), None) or \
        next(((p, s) for p in (_cuts(before, True) if before else [])
              for s in openings[:1] + openings[-1:] if find(p, s) == a), None)
    if not pick:
        return None
    prefix, start = pick
    if single:
        return [prefix, start, "", ""]
    done = a + len(start)
    for end in _cuts(last, True):
        k = b - len(end)
        if k >= done and low.find(end.casefold(), done) == k:
            return [prefix, start, end, ""]
    # The end words come earlier in the quote too: name what follows it.
    for end in _cuts(last, True):
        if b - len(end) < done:
            continue
        for suffix in (_cuts(after, False) if after else [])[:3]:
            k = done
            while True:
                k = low.find(end.casefold(), k)
                if k < 0 or low[k + len(end):].lstrip().startswith(suffix.casefold()):
                    break
                k += 1
            if k == b - len(end):
                return [prefix, start, end, suffix]
    return None


def text_fragment_url(url: str, quote: str, page_text: str = "") -> str:
    """`url` with a text fragment naming the quote's first and last words. The browser looks for
    them and marks what lies between; when the live page no longer has them it just opens.

    The browser takes the FIRST place each part occurs. `page_text` (the stored copy) lets the
    words be lengthened, or the words before the quote added, until that first place is the
    quote. When that cannot be done the parts are the plain first and last words."""
    lines = [ln.strip() for ln in page_frame.strip(quote or "").splitlines()
             if ql.normalise(ln)[0] and not _SITE_LINE.search(ln)]
    if not url or not url.startswith(("http://", "https://")) or not lines:
        return url
    enc = lambda s: _pct(s, safe="").replace("-", "%2D")          # noqa: E731
    got, text = None, _page_lines(page_text)
    for skip in range(min(3, len(lines)) if text else 0):
        # A heading the contents list prints too, under the same chapter: start on the next line.
        got = got or _precise("\n".join(lines[skip:]), text)
    if got:
        prefix, start, end, suffix = got
        frag = ((enc(prefix) + "-," if prefix else "") + enc(start) + ("," + enc(end) if end else "")
                + (",-" + enc(suffix) if suffix else ""))
    elif len(lines) == 1 and len(lines[0]) <= 60:
        frag = enc(" ".join(lines[0].split()))
    else:
        start, end = _ends(lines[0], False), _ends(lines[-1], True)
        frag = enc(start) if start == end else f"{enc(start)},{enc(end)}"
    base, _, anchor = url.partition("#")
    return f"{base}#{anchor}:~:text={frag}"


def plain_text(raw: str) -> str:
    """The page's words, one block per line, as `build` searches them."""
    return _nodes(sanitise(raw))[0]
