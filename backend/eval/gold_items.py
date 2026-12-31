"""One interface over the two gold (answer-key) sources the evaluation tools read.

    load_gold_items(source="panel")       # the panel's Round-1/Round-2 Database workbooks
    load_gold_items(source="benchmark")   # the paper benchmark's built items table

A GoldItem is ONE thing the pipeline is expected to cite: an (economy, indicator, law, article)
target, or an (economy, indicator, law) target when the source names no article. Both sources
are reduced to the same shape so every downstream tool (tools/stage_ledger.py) is written once.

Panel source
    Reuses `ground_truth.load_labels` unchanged and mirrors `tools/provision_scorecard.
    key_provisions` exactly for the article-level items — one item per cited section of every
    `kind == "provision"` row, NOT de-duplicated, every law of the row attached to every section
    of the row (the workbook gives no law↔section correspondence). That is deliberate: the
    ledger's output-side numbers must reproduce the scorecard's on the same run, or one of the two
    is wrong. Rows that name no section add one LAW-level item per cited law — including the
    rows that only state an absence ("no infrastructure requirement"), which were dropped here
    until 2026-12-22 although stating them is part of the analysts' work.
    `ground_truth` restricts itself to pillars 6–7; the panel source cannot serve other pillars.

Benchmark source
    Read AT RUNTIME from the private nested repository under `research/` (or the directory named
    by VERITRADE_BENCHMARK_DIR). Nothing from it is copied into this repository: no rows, no law
    names, no text. If it is absent the loader raises `GoldSourceUnavailable` with the path it
    looked in — it never falls back silently to the panel source, because a ledger computed on
    the wrong label set looks exactly like a ledger computed on the right one.
    The table's `indicator_id` is already RDTII 2.1 numbering (its DTRI numbering differs and was
    re-keyed by content upstream; `dtri_code` is ignored here on purpose). Law aliases (English ↔
    native name ↔ number) are attached per (economy, English name) from `law_aliases.csv`.
"""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..config import ROOT

SOURCES = ("panel", "benchmark")

#: ISO-3166 alpha-3 → the two-letter economy codes the pipeline and its outputs use. Generic
#: country codes, not benchmark data. An ISO3 not listed here keeps its ISO3 as its code.
ISO3_TO_CODE = {
    "SGP": "SG", "AUS": "AU", "MYS": "MY", "CHN": "CN", "IND": "IN", "MNG": "MN",
    "THA": "TH", "RUS": "RU", "IDN": "ID", "LAO": "LA", "TLS": "TL",
}

_IND_RE = re.compile(r"^\s*P?(\d{1,2})\s*[.\-]\s*I?(\d{1,2}(?:\.\d{1,2})?)\s*$", re.I)
_BENCH_DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GoldSourceUnavailable(FileNotFoundError):
    """The requested gold source is not on this machine. Tests skip on it; tools exit on it."""


def norm_indicator(raw: str) -> str | None:
    """'6.1' / 'P6-I1' / 'p6.i1' → 'P6-I1'. None for anything that is not an indicator id.

    The part after the pillar is kept as WRITTEN: 4.01 (patent applications) and 4.1 (trade
    secrets) are two indicators, and read as a number they were one, so a row filed under either
    counted for the other. Same for 12.01, and 12.4.1 keeps its last part."""
    m = _IND_RE.match(raw or "")
    return f"P{int(m.group(1))}-I{m.group(2)}" if m else None


def _is_inverted(indicator_id: str) -> bool:
    from ..rdtii import is_inverted
    code = re.sub(r"^P(\d+)-I", r"\1.", indicator_id)      # the other ten pillars go by code: 4.6
    return is_inverted(indicator_id) or is_inverted(code)


def finding_kind(score: float | None, indicator_id: str, inverted: bool | None = None,
                 says_absent: bool = False) -> str:
    """"measure" or "absence": which of the two an answer-key row records.

    THE SCORE DECIDES. RDTII scores 0 where nothing restrictive was found, so on an ordinary
    indicator a 0 row is an absence whatever law and article it cites. Indicators worded as a
    LACK ("Lack of a dedicated framework …") are inverted: there 0 means the framework EXISTS
    (a measure to be found) and 1 means it does not. Any middle score is a measure.

    The wording of the comment is NOT a reliable rule and is only a fallback for a row without a
    score: read over the pillar 6-7 key, about half of the 0-scored rows never say "no" or
    "does not" (they describe the permissive rule and leave the conclusion to the score), and a
    few scored rows do say it, about something else.

    `inverted` — the source's own flag; None asks the scoring rubric."""
    if score is None:
        return "absence" if says_absent else "measure"
    inv = _is_inverted(indicator_id) if inverted is None else inverted
    return "absence" if score == (1.0 if inv else 0.0) else "measure"


@dataclass
class GoldItem:
    item_id: str
    source: str                  # panel | benchmark
    split: str                   # benchmark split; "panel" for the panel source
    economy: str                 # two-letter code (SG …)
    pillar: int
    indicator_id: str            # P6-I1 …
    level: str                   # "article" (law + cited article) | "law" (law only)
    law_names: list[str] = field(default_factory=list)    # every name the law goes by
    law_numbers: list[str] = field(default_factory=list)  # official numbers / short refs
    urls: list[str] = field(default_factory=list)         # URLs that identify THIS law
    article: str = ""            # the citation as the source writes it ("21(1)", "199")
    finding: str = ""            # the source's own word (benchmark: restriction | no_restriction)
    # What the analysts RECORDED, whichever source it came from: "measure" — this law imposes it;
    # "absence" — this law is cited to show it is not there. See `finding_kind`.
    kind: str = "measure"
    gold_score: float | None = None
    # The panel justification records an absence ("does not mandate …") while still citing
    # articles — see provision_scorecard.key_provisions. Benchmark: finding == no_restriction.
    contested: bool = False


# ─────────────────────────── panel ───────────────────────────
def _panel_items(economies: set[str] | None, pillars: set[int] | None) -> list[GoldItem]:
    from .ground_truth import _ABSENCE_RE, load_labels
    from .harness import label_section_key

    out: list[GoldItem] = []
    for n, r in enumerate(load_labels()):
        says_absent = r.kind == "absence"
        kind = finding_kind(r.raw_score, r.indicator_id, says_absent=says_absent)
        if says_absent and kind != "absence":
            continue             # negative wording under a scored measure, and no article: no target
        if economies and r.economy not in economies:
            continue
        if pillars and r.pillar not in pillars:
            continue
        contested = bool(_ABSENCE_RE.search(r.impact or ""))
        common = dict(source="panel", split="panel", economy=r.economy, pillar=r.pillar,
                      indicator_id=r.indicator_id, law_names=list(r.laws),
                      urls=list(r.portal_urls + r.other_urls), gold_score=r.raw_score,
                      contested=contested, kind=kind)
        secs = [s for s in r.sections if label_section_key(s)]
        if secs:
            for j, sec in enumerate(secs):
                out.append(GoldItem(item_id=f"panel-{r.economy}-{n:03d}-{j}", level="article",
                                    article=sec, **common))
        elif r.laws:
            for j, law in enumerate(r.laws):
                c = dict(common, law_names=[law])
                out.append(GoldItem(item_id=f"panel-{r.economy}-{n:03d}-L{j}", level="law", **c))
    return out


# ─────────────────────────── benchmark ───────────────────────────
def benchmark_dir() -> Path:
    """The built benchmark directory: VERITRADE_BENCHMARK_DIR, else the newest dated build."""
    env = os.environ.get("VERITRADE_BENCHMARK_DIR")
    if env:
        p = Path(env)
        if not (p / "items.csv").is_file():
            raise GoldSourceUnavailable(
                f"VERITRADE_BENCHMARK_DIR={p} has no items.csv")
        return p
    build = ROOT / "research" / "benchmark" / "build"
    dated = sorted(d for d in build.glob("*") if d.is_dir() and _BENCH_DATE_DIR.match(d.name)) \
        if build.is_dir() else []
    for d in reversed(dated):
        if (d / "items.csv").is_file():
            return d
    raise GoldSourceUnavailable(
        f"benchmark gold source not found: no {build}/<YYYY-MM-DD>/items.csv. It lives in the "
        f"private nested repository under research/ (not part of this repository); clone it "
        f"there or set VERITRADE_BENCHMARK_DIR to a build directory.")


_URL_SPLIT = re.compile(r"[\s;|,]+")
_BARE_INT = re.compile(r"^\d+$")


def alias_key(name: str) -> str:
    """Join key for the alias table: case, spacing and punctuation-insensitive, so a cell that
    writes "Law No.5" finds the alias row written "Law No. 5"."""
    return re.sub(r"[\W_]+", "", (name or "").casefold())


def _read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="", errors="replace") as f:
        return list(csv.DictReader(f))


def _benchmark_items(splits: set[str] | None, economies: set[str] | None,
                     pillars: set[int] | None, directory: Path | None) -> list[GoldItem]:
    from .harness import label_section_key

    d = Path(directory) if directory else benchmark_dir()
    if not (d / "items.csv").is_file():
        raise GoldSourceUnavailable(f"no items.csv in {d}")
    aliases: dict[tuple[str, str], list[dict]] = {}
    if (d / "law_aliases.csv").is_file():
        for a in _read_csv(d / "law_aliases.csv"):
            aliases.setdefault((a.get("iso3", ""), alias_key(a.get("law_name_en") or "")), []
                               ).append(a)

    out: list[GoldItem] = []
    for r in _read_csv(d / "items.csv"):
        iso3 = (r.get("iso3") or "").strip()
        econ = ISO3_TO_CODE.get(iso3, iso3)
        try:
            pillar = int(r.get("pillar") or 0)
        except ValueError:
            continue
        ind = norm_indicator(r.get("indicator_id") or "")
        if not ind:
            continue
        if splits and r.get("split") not in splits:
            continue
        if economies and econ not in economies:
            continue
        if pillars and pillar not in pillars:
            continue
        names = [r.get(k, "").strip() for k in ("law_name", "law_name_en", "law_name_native")]
        nums = [(r.get("law_number") or "").strip()]
        for key in {(iso3, alias_key(n)) for n in names[:2] if n}:
            for a in aliases.get(key, []):
                names.append((a.get("law_name_native") or "").strip())
                nums.append((a.get("law_number") or "").strip())
        names = list(dict.fromkeys(n for n in names if n))
        nums = list(dict.fromkeys(n for n in nums if n))
        # A URL attributed to the whole CELL is shared by every law in it, so it does not
        # identify this law; only law-scoped URLs are used as identity keys.
        urls = [u for u in _URL_SPLIT.split(r.get("gold_urls") or "") if u.startswith("http")] \
            if (r.get("url_scope") or "").strip() == "law" else []
        article = (r.get("article") or "").strip()
        level = "article" if article and label_section_key(article) else "law"
        try:
            score = float(r["gold_score"]) if (r.get("gold_score") or "").strip() else None
        except ValueError:
            score = None
        finding = (r.get("finding") or "").strip()
        inv = (r.get("inverted") or "").strip().lower()
        # The table derives its flag from titles that start with "Lack of". 4.6 does not, yet the
        # Methodology scores it 0 when the procedures and remedies EXIST: the rubric adds those.
        kind = finding_kind(score, ind, True if inv == "true" else _is_inverted(ind),
                            says_absent=finding == "no_restriction" and not _is_inverted(ind))
        out.append(GoldItem(
            item_id=r.get("item_id") or "", source="benchmark", split=r.get("split") or "",
            economy=econ, pillar=pillar, indicator_id=ind, level=level, law_names=names,
            law_numbers=nums, urls=urls, article=article if level == "article" else "",
            finding=finding, gold_score=score, contested=(finding == "no_restriction"), kind=kind))
    # The same law is cited in many cells, and only some of them carry a law-scoped URL or a
    # number. Identity is a property of the LAW, not of the cell, so pool it per (economy,
    # cited name): otherwise one citation of an Act matches by URL and its sibling — same Act,
    # cell-scoped URL — reads as "not discovered".
    pooled: dict[tuple[str, str], tuple[list, list]] = {}
    for it in out:
        key = (it.economy, it.law_names[0].strip().lower() if it.law_names else "")
        u, n = pooled.setdefault(key, ([], []))
        u.extend(it.urls)
        n.extend(it.law_numbers)
    for it in out:
        u, n = pooled[(it.economy, it.law_names[0].strip().lower() if it.law_names else "")]
        it.urls = list(dict.fromkeys(it.urls + u))
        it.law_numbers = list(dict.fromkeys(it.law_numbers + n))
    return out


def load_gold_items(source: str = "panel", *, splits=None, economies=None, pillars=None,
                    directory: str | Path | None = None) -> list[GoldItem]:
    """Gold items from either source, filtered. `splits` applies to the benchmark only (the
    panel source has a single implicit split, "panel"); `economies` takes two-letter codes."""
    econ = {e.upper() for e in economies} if economies else None
    pil = {int(p) for p in pillars} if pillars else None
    if source == "panel":
        return _panel_items(econ, pil)
    if source == "benchmark":
        sp = set(splits) if splits else None
        return _benchmark_items(sp, econ, pil, Path(directory) if directory else None)
    raise ValueError(f"unknown gold source {source!r}; expected one of {SOURCES}")


def is_bare_number(s: str) -> bool:
    """A law number that is only digits ("71") is not an identity: in numbered-instrument
    systems the same number recurs across instrument types and years. Callers must not match
    on it alone."""
    return bool(_BARE_INT.match((s or "").strip()))
