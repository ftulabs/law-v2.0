"""Pages asked for once per run, for discovery that makes one pass per indicator.

Nine indicators read the same portal index, the same catalogue and many of the same laws. While
`sharing()` is open every answer is kept in memory and the next pass is served from it, so nine
passes cost a portal one set of pages plus the searches that differ. Outside it (the default
"pillar" mode, the corpus builder, tools) nothing here does anything.

A page that failed is asked for again by ONE later pass, as a pillar 6 and 7 run would, and after
that the failure is served too: a dead portal is not asked nine times.
"""
from __future__ import annotations

import functools
import hashlib
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

_MAX_ITEM = 32 * 2 ** 20
_MAX_TOTAL = 256 * 2 ** 20
_ASKED_BY = 2                                   # passes that may ask for a page that fails
_ANSWERS = (200, 204, 404, 410)                 # "no such page" is an answer; it stays the same
_DROP = {"content-encoding", "transfer-encoding", "content-length"}   # the body is decoded


class Memo:
    def __init__(self) -> None:
        self.began = time.monotonic()
        self.passes = 0
        self.sent = self.reused = 0
        self.dry: dict[str, int] = {}           # site -> passes whose web searches all came back empty
        self.replayed = False                   # the last answer handed out was a kept one
        self._kept: OrderedDict[tuple, tuple[object, int]] = OrderedDict()
        self._failed: dict[tuple, tuple[set[int], object]] = {}
        self._size = 0
        self._lock = threading.Lock()

    def begin_pass(self) -> None:
        self.passes += 1
        self.replayed = False

    def has(self, key: tuple) -> bool:
        if key in self._kept:
            return True
        asked, _ = self._failed.get(key, (set(), None))
        return len(asked) >= _ASKED_BY and self.passes not in asked

    def through(self, key: tuple, ask, good, size):
        """The kept outcome of `key`, or `ask()`, kept. An exception is an outcome too."""
        with self._lock:
            if self.has(key):
                self.reused += 1
                self.replayed = True
                if key in self._kept:
                    self._kept.move_to_end(key)
                    return self._kept[key][0]
                outcome = self._failed[key][1]
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome
        self.sent += 1
        self.replayed = False
        try:
            out = ask()
        except Exception as exc:
            self._fail(key, exc)
            raise
        if good(out):
            self._keep(key, out, size(out))
        else:
            self._fail(key, out)
        return out

    def drop(self, url: str) -> None:
        """The caller judged this page to be a refusal: it counts as a failure, not an answer."""
        key = _key(httpx.Request("GET", url))
        if self.replayed or key not in self._kept:
            return
        with self._lock:
            page, size = self._kept.pop(key)
            self._size -= size
        self._fail(key, page)

    def _fail(self, key: tuple, outcome) -> None:
        with self._lock:
            asked, _ = self._failed.get(key, (set(), None))
            self._failed[key] = (asked | {self.passes}, outcome)

    def _keep(self, key: tuple, out, size: int) -> None:
        if size > _MAX_ITEM:
            return
        with self._lock:
            self._size += size - (self._kept.pop(key, (None, 0))[1])
            self._kept[key] = (out, size)
            while self._size > _MAX_TOTAL:
                self._size -= self._kept.popitem(last=False)[1][1]


_ACTIVE: ContextVar[Memo | None] = ContextVar("veritrade_run_requests", default=None)


def active() -> Memo | None:
    return _ACTIVE.get()


@contextmanager
def sharing():
    """Reuse every answer until the block ends."""
    token = _ACTIVE.set(Memo())
    try:
        yield _ACTIVE.get()
    finally:
        _ACTIVE.reset(token)


def replayed() -> bool:
    """The last answer came from memory: no pause is owed to the portal, and it is not one more
    question for the run's count of unanswered pages."""
    memo = active()
    return bool(memo and memo.replayed)


def _key(request: httpx.Request) -> tuple:
    return request.method, str(request.url), hashlib.sha1(request.read()).hexdigest()


def _good(resp: httpx.Response) -> bool:
    from .portal import looks_like_a_challenge                      # noqa: PLC0415
    if resp.status_code not in _ANSWERS:
        return False
    kind = (resp.headers.get("content-type") or "").lower()
    return not (("html" in kind or "text" in kind or not kind) and resp.content
                and looks_like_a_challenge(resp.text))


def _copy(r: httpx.Response) -> httpx.Response:
    """A fresh object over the same bytes: an adapter may set the encoding of the one it got."""
    new = httpx.Response(r.status_code, content=r.content, request=r.request,
                         # bytes: a file name in Cyrillic cannot be written back as text
                         headers=[(k, v) for k, v in r.headers.raw
                                  if k.lower().decode("ascii", "ignore") not in _DROP],
                         default_encoding=r.default_encoding)
    new.history = list(r.history)
    return new


class ReusingClient(httpx.Client):
    """An `httpx.Client` whose answers are shared by the passes of one run."""

    def __init__(self, memo: Memo, **kw) -> None:
        super().__init__(**kw)
        self._memo = memo

    def send(self, request: httpx.Request, **kw) -> httpx.Response:
        if kw.get("stream"):
            return super().send(request, **kw)
        ask = functools.partial(super().send, request, **kw)
        return _copy(self._memo.through(_key(request), ask, _good, lambda r: len(r.content)))

    def holds(self, url: str) -> bool:
        return self._memo.has(_key(httpx.Request("GET", url)))


def client(**kw) -> httpx.Client:
    memo = active()
    return ReusingClient(memo, **kw) if memo else httpx.Client(**kw)


def holds(client, url: str) -> bool:
    """Whether asking this client for `url` would reach the portal at all (False) or not."""
    ask = getattr(type(client), "holds", None)
    return bool(ask and ask(client, url))


def get(url: str, **kw) -> httpx.Response:
    """`httpx.get`, reused inside `sharing()`."""
    memo = active()
    if memo is None:
        return httpx.get(url, **kw)
    key = _key(httpx.Request("GET", url, params=kw.get("params")))
    return _copy(memo.through(key, lambda: httpx.get(url, **kw), _good, lambda r: len(r.content)))


def reused(fetch):
    """For `scrapling_fetch.fetch`, which does not go through httpx."""
    @functools.wraps(fetch)
    def wrapped(url, *a, **kw):
        memo = active()
        if memo is None:
            return fetch(url, *a, **kw)
        from .portal import looks_like_a_challenge                  # noqa: PLC0415

        def good(res) -> bool:
            return res is not None and not (
                len(res.body) < 2 ** 20
                and looks_like_a_challenge(res.body.decode("utf-8", "ignore")))
        return memo.through(("browser", url, ""), lambda: fetch(url, *a, **kw), good,
                            lambda res: len(res.body))
    return wrapped
