"""China — the national database of administrative regulations (国家行政法规库, xzfg.moj.gov.cn).

The State Council Gazette prints a regulation once, as it stood on that day; an amendment is
printed as a decision on its own. So the text found there may be twenty years old. The Ministry of
Justice keeps every regulation of the State Council that is in force, in its present wording, and
lists them ten to a page (603 on 2027-01-01). The site publishes no robots.txt (404).

The list is walked once and kept on disk for two weeks. Its search form ignores the title asked
for in the address, so titles are matched here, over the whole list.
"""
from __future__ import annotations

import re
import time
import urllib.parse
from typing import Callable

from bs4 import BeautifulSoup

from . import adapter_cn_gazette as G

Log = Callable[[str], None]
LIST = "https://xzfg.moj.gov.cn/search2.html"
_FILE = "regulations.json"
_DAYS = 14
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})公布")
_TOTAL = re.compile(r'total"[^>]*value="(\d+)"')


def parse_rows(html: str) -> list[list[str]]:
    """[url, title, date] of every regulation one page lists."""
    out = []
    for li in BeautifulSoup(html or "", "html.parser").select("li.list-item"):
        a = li.select_one(".title a[href]")
        if a is None:
            continue
        when = _DATE.search(re.sub(r"\s+", "", li.get_text("")))
        out.append([urllib.parse.urljoin(LIST, a["href"]), a.get_text("", strip=True),
                    when.group(1) if when else ""])
    return out


def rows(client, log: Log) -> list[list[str]]:
    """Every administrative regulation in force: [url, title, date of its present wording]."""
    from .adapter_regulator_listing import _Pacer                   # noqa: PLC0415
    kept = G._load(_FILE)
    if kept.get("rows") and time.time() - float(kept.get("at") or 0) < _DAYS * 86400:
        return kept["rows"]
    pacer, got, seen, page, total = _Pacer(G._MIN_INTERVAL_S), [], set(), 1, None
    while total is None or len(got) < total:
        resp = pacer.get(client, f"{LIST}?PageIndex={page}", log, tries=2)
        if resp is None:
            break
        m = _TOTAL.search(resp.text)
        total = int(m.group(1)) if m else total or 0
        new = [r for r in parse_rows(resp.text) if r[0] not in seen]
        if not new:
            break
        seen.update(r[0] for r in new)
        got += new
        page += 1
    if total and len(got) >= 0.95 * total:
        G._save(_FILE, {"at": time.time(), "rows": got})
    else:
        log(f"[cn_regulations] the list was cut short: {len(got)} of {total or '?'}")
        got = max(got, kept.get("rows") or [], key=len)
    log(f"[cn_regulations] {len(got)} administrative regulations in force")
    return got
