"""Researchers' accept / reject decisions on result rows — kept across runs.

A run id is the wrong key for a human decision. The same provision of the same law, mapped to
the same indicator with the same quote, comes back on every run; a researcher who checked it on
Monday should see Monday's decision on Tuesday's run instead of being asked again. So a verdict
is keyed by WHAT was judged:

    economy · canonical source URL · provision label · indicator id · hash of the quote

and the run and row it was made on are stored only as provenance. A changed quote is a different
claim and gets a new key: the earlier decision was about other words.

Every decision is a new row (nothing is overwritten), so the history of a key is its audit
trail; "the" verdict for a key is its most recently saved row (highest id). The read API at the bottom (filtered list,
CSV export) is what an admin view will use later.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import Column, Integer, String, Table, Text, func, insert, select

from .engine import get_engine, metadata

VERDICTS = ("accept", "reject")
#: The other decision kept here: which section a row belongs to. It has a key of its own
#: (`role_key`), so moving a row never overwrites what was said about its quote.
ROLES = ("core", "reference")
REASON_MAX = 500

quote_verdicts = Table(
    "quote_verdicts", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("verdict_key", String(64), index=True, nullable=False),
    Column("economy", String, index=True),
    Column("law_url", Text),               # canonical form — part of the key
    Column("law_name", Text),
    Column("provision_label", Text),       # as shown, e.g. "第十五条" / "Section 26"
    Column("indicator_id", String, index=True),
    Column("snippet_sha", String(64)),
    Column("snippet", Text),               # the words judged, so an export reads on its own
    Column("verdict", String, nullable=False),   # "accept" | "reject"; "core" | "reference" for a move
    Column("reason", Text),
    Column("reviewer_id", String, index=True),
    Column("reviewer_name", String),
    Column("decided_at", String, index=True),    # ISO-8601 UTC
    Column("run_id", String),              # provenance only — NOT part of the key
    Column("mapping_id", String),
    Column("match_status", String),        # what "Check the quote" found when this was decided
)

_ready = False


def ensure_table() -> None:
    global _ready
    if not _ready:
        metadata.create_all(get_engine(), tables=[quote_verdicts])
        _ready = True


# ─────────────────────────── the key ───────────────────────────
_TRACKING = re.compile(r"^(utm_|fbclid$|gclid$)", re.I)


def canonical_url(url: str | None) -> str:
    """One spelling per document: lower-case scheme and host, no default port, no fragment,
    no tracking parameters, sorted query, no trailing slash. `http` and `https` are the same
    law on every portal this tool reads."""
    u = (url or "").strip()
    if not u:
        return ""
    parts = urlsplit(u)
    host = (parts.hostname or "").lower()
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                             if not _TRACKING.match(k)))
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, query, ""))


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


def label_form(label: str | None) -> str:
    return _norm(label).casefold()


def snippet_hash(snippet: str | None) -> str:
    """Whitespace and Unicode-form insensitive; any change of characters is a new hash."""
    return hashlib.sha256(_norm(snippet).encode("utf-8")).hexdigest()


def _econ(economy) -> str:
    return str(getattr(economy, "value", economy) or "").upper()


def verdict_key(economy, source_url: str, provision_label: str, indicator_id: str,
                snippet: str) -> str:
    raw = "\x1f".join((_econ(economy), canonical_url(source_url), label_form(provision_label),
                       (indicator_id or "").strip().upper(), snippet_hash(snippet)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def key_for(m) -> str:
    """Key of a result row (an EvidenceMapping or anything with the same attributes)."""
    return verdict_key(m.economy, m.source_url, m.article_section, m.indicator_id,
                       m.verbatim_snippet)


def role_key(m) -> str:
    return hashlib.sha256(f"role\x1f{key_for(m)}".encode("utf-8")).hexdigest()


# ─────────────────────────── write ───────────────────────────
def record(m, verdict: str, *, reason: str = "", reviewer_id: str = "",
           reviewer_name: str = "", match_status: str | None = None,
           when: datetime | None = None) -> dict:
    """Save one decision on row `m`. Returns the stored record."""
    if verdict not in VERDICTS + ROLES:
        raise ValueError(f"verdict must be one of {VERDICTS + ROLES}, got {verdict!r}")
    ensure_table()
    row = {
        "verdict_key": role_key(m) if verdict in ROLES else key_for(m),
        "economy": _econ(m.economy),
        "law_url": canonical_url(m.source_url),
        "law_name": m.law_name,
        "provision_label": m.article_section,
        "indicator_id": m.indicator_id,
        "snippet_sha": snippet_hash(m.verbatim_snippet),
        "snippet": m.verbatim_snippet,
        "verdict": verdict,
        "reason": (reason or "").strip()[:REASON_MAX] or None,
        "reviewer_id": reviewer_id or None,
        "reviewer_name": reviewer_name or None,
        "decided_at": (when or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "run_id": getattr(m, "run_id", None),
        "mapping_id": getattr(m, "mapping_id", None),
        "match_status": match_status,
    }
    with get_engine().begin() as c:
        c.execute(insert(quote_verdicts).values(**row))
    return row


# ─────────────────────────── read ───────────────────────────
def _rows(q) -> list[dict]:
    ensure_table()
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(q).fetchall()]


def latest(key: str) -> dict | None:
    q = (select(quote_verdicts).where(quote_verdicts.c.verdict_key == key)
         .order_by(quote_verdicts.c.id.desc()).limit(1))
    rows = _rows(q)
    return rows[0] if rows else None


def latest_for(m) -> dict | None:
    return latest(key_for(m))


def history(key: str) -> list[dict]:
    return _rows(select(quote_verdicts).where(quote_verdicts.c.verdict_key == key)
                 .order_by(quote_verdicts.c.id.desc()))


def latest_for_many(rows) -> dict[str, dict]:
    """{verdict_key: latest record} for many result rows in one query."""
    keys = list({key_for(m) for m in rows})
    if not keys:
        return {}
    out: dict[str, dict] = {}
    for r in _rows(select(quote_verdicts).where(quote_verdicts.c.verdict_key.in_(keys))
                   .order_by(quote_verdicts.c.id.asc())):
        out[r["verdict_key"]] = r            # ascending, so the last write per key wins
    return out


def role_moves() -> dict[str, dict]:
    """{role_key: latest move} of every row a reviewer moved between the two sections."""
    return {r["verdict_key"]: r for r in reversed(list_verdicts(kind=ROLES))}


def list_verdicts(*, economy: str | None = None, indicator_id: str | None = None,
                  verdict: str | None = None, reviewer_id: str | None = None,
                  since: str | None = None, until: str | None = None,
                  latest_only: bool = True, limit: int | None = None,
                  kind: tuple = VERDICTS) -> list[dict]:
    """Decisions, newest first. `latest_only` collapses each key to its current verdict
    (the filters then apply to that current verdict); off, every decision is listed. `kind` is
    `VERDICTS` (checks of the quote) or `ROLES` (moves between core and extended reference)."""
    t = quote_verdicts
    q = select(t).where(t.c.verdict.in_(kind))
    if latest_only:
        newest = (select(t.c.verdict_key, func.max(t.c.id).label("mx"))
                  .group_by(t.c.verdict_key).subquery())
        q = q.join(newest, t.c.id == newest.c.mx)
    if economy:
        q = q.where(t.c.economy == _econ(economy))
    if indicator_id:
        q = q.where(t.c.indicator_id == indicator_id)
    if verdict:
        q = q.where(t.c.verdict == verdict)
    if reviewer_id:
        q = q.where(t.c.reviewer_id == reviewer_id)
    if since:
        q = q.where(t.c.decided_at >= since)
    if until:
        q = q.where(t.c.decided_at <= until)
    q = q.order_by(t.c.decided_at.desc(), t.c.id.desc())
    if limit:
        q = q.limit(limit)
    return _rows(q)


EXPORT_COLUMNS = ["decided_at", "economy", "law_name", "law_url", "provision_label",
                  "indicator_id", "verdict", "reason", "reviewer_name", "reviewer_id",
                  "match_status", "snippet", "run_id", "mapping_id", "verdict_key"]


def export_csv(**filters) -> str:
    """The filtered list as CSV text (UTF-8, header row), for the admin side."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in list_verdicts(**filters):
        w.writerow(r)
    return buf.getvalue()
