"""Pass a portal's JavaScript check ONCE per run, before the portal has to ask.

sso.agc.gov.sg sits behind AWS WAF. A visitor's browser runs the WAF's script on the first page
and is given a token in a cookie; a client that never runs the script is counted, and is answered
HTTP 202 with a check page instead of the document. Two runs of 2026-12-23 (04:00 and 23:38) were
let through for exactly six requests (robots.txt, four index windows, one Act) and refused from
the seventh, at 6 s a request; in September 29 Acts at 2 s passed. So it is the missing token that
is counted, not the pace, and slowing down does not help until it reaches ~5 requests in 5 minutes.

So the stealth browser opens the portal's front page, as any reader's browser would, and the token
it is given goes with every later request to that host: index and documents. Nothing is solved or
faked: a portal that shows a CAPTCHA gives no token, and then the run goes on without one and
reports what it was refused. Only hosts in `settings.crawl_clearance_hosts` are opened.
"""
from __future__ import annotations

import threading
import time
from urllib.parse import urlsplit

from ..config import settings
from ..console import safe_log

#: The cookie AWS WAF hands to a browser that ran its script. The only one we carry on.
TOKEN = "aws-waf-token"
_RETRY_AFTER = 600.0            # a browser that got no token is not sent again for this long
_held: dict[str, tuple[float, dict]] = {}       # host -> (when, headers; {} = we got none)
_lock = threading.Lock()


def forget(host: str) -> None:
    """The host refused us although we carried a token: it ran out, so the next request gets a new
    one. A token refused within a minute of its issue did not run out, and another will not help."""
    when, headers = _held.get(host, (0.0, {}))
    if headers and time.monotonic() - when >= 60:
        _held.pop(host, None)


def headers_for(url: str, log=safe_log) -> dict:
    """The headers that go with a request to `url`: {} for every host that needs none."""
    host = urlsplit(url).netloc.lower()
    lasts = settings.crawl_clearance_hosts.get(host)
    if not lasts or not settings.fetch_browser_on_block:
        return {}
    with _lock:
        when, headers = _held.get(host, (None, {}))
        if when is None or time.monotonic() - when >= (lasts if headers else _RETRY_AFTER):
            token = _token(f"https://{host}/", log)
            headers = {"Cookie": f"{TOKEN}={token}"} if token else {}
            _held[host] = (time.monotonic(), headers)
        return dict(headers)


def _token(root: str, log) -> str | None:
    from . import fetch, robots, scrapling_fetch                       # noqa: PLC0415
    if not scrapling_fetch.available() or not robots.allowed(root)[0]:
        return None
    host = urlsplit(root).netloc
    fetch._polite_wait(host, root)
    token = scrapling_fetch.browser_cookie(root, TOKEN, log=log)
    fetch._last_request[host] = time.monotonic()
    log(f"[clearance] {host}: " + ("the browser check is passed" if token else
        "the browser was given no token; going on without one, the portal may refuse us"))
    return token
