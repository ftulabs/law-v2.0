"""Flag any DISCOVERY TERM that is a gold law's name or number.

    python tools/check_terms_vs_gold.py                    # every source in data/sources.yaml
    python tools/check_terms_vs_gold.py --economies CN ID RU IN

A search term must be an obligation or a concept ("server located in the territory", "retain
for not less than"), never an instrument's title, number or abbreviation: a title finds the one
law it names, which is the hard-coded answer the rules forbid and the paper cannot report as
discovery. This tool loads the gold law names AT RUNTIME from both gold sources
(`backend/eval/gold_items.py::load_gold_items` — the panel Database and the private benchmark)
and checks every term in `data/sources.yaml` (`queries`, `queries_p<N>`, `queries_by_indicator`)
and in the native vocabulary of pillars 1-5 and 8-12 (`backend/rdtii/query_terms_wide_i18n.py`)
against the gold laws of the SAME economy. Nothing from the gold data is written anywhere: the
report names the term and which rule it tripped, and prints the matched gold name only to the
terminal.

Rules (on case-folded text with quotes, boolean operators, punctuation and — for CJK — spaces
removed):
  name      the term equals a gold name, or CONTAINS one (names under 4 characters ignored)
  core      the term equals a gold name's CORE — the name with its instrument type, number,
            year, country prefix ("中华人民共和国", "of the People's Republic of China") and
            title brackets stripped (网络安全法 → still a name; "Personal Data Protection" from
            "Law No.27 on Personal Data Protection 2022")
  title     the term is a large contiguous piece of a gold title (>= 3 words / 5 CJK
            characters, and >= 60 % of the title's core)
  number    the term carries a gold law's official number ("152-FZ", "11/POJK.03/2022")

Limit, stated once: gold names that exist only in English (the benchmark's ID and RU rows)
cannot catch a native-language title. Those terms were reviewed by hand; see the comment on the
`id_bpk` entry in data/sources.yaml.

Exit status 1 when a `queries_by_indicator` term is flagged (the per-indicator vocabulary is
the one this rule governs); flags in the legacy pillar lists are reported but do not fail.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.eval.gold_items import (GoldSourceUnavailable, is_bare_number,  # noqa: E402
                                     load_gold_items)
from backend.pipeline.discovery import load_sources  # noqa: E402

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_OPS = re.compile(r"\b(?:AND|OR|NOT)\b")
_PUNCT = re.compile(r"[\"'“”‘’《》〈〉「」()（）\[\]{}.,;:!?、，。；：·\-–—/\\]+")
_NUM = re.compile(r"(?<![\w/])\d{1,5}(?:[-/][0-9A-Za-zА-Яа-я][0-9A-Za-zА-Яа-я.]*)+")
_TYPE_WORDS = re.compile(
    r"\b(?:the|law|laws|act|acts|no|number|regulation|regulations|rules?|decree|order|"
    r"federal|presidential|government|minister|ministry|of|on|republic|indonesia|india|"
    r"russian|federation|china|people'?s|peoples|amendment|amendments|to|and|interim|"
    r"measures?|provisions?|administrative|administration|for|the)\b|\b(?:19|20)\d{2}\b|\b\d+\b",
    re.I)


def norm(text: str) -> str:
    t = _OPS.sub(" ", text or "")
    t = _PUNCT.sub(" ", t).casefold()
    t = " ".join(t.split())
    if _CJK.search(t):
        t = t.replace(" ", "")
    return t


def core(name: str) -> str:
    """The name without its instrument type/number/year/country — the 'subject' of a title."""
    n = name or ""
    inner = re.findall(r"《([^》]+)》", n)
    if inner:
        n = inner[0]
    n = n.replace("中华人民共和国", "")
    if _CJK.search(n):
        return norm(n)
    n = re.sub(r"of the people'?s republic of china", " ", n, flags=re.I)
    return norm(_TYPE_WORDS.sub(" ", n))


def numbers(it) -> set[str]:
    out = {n.strip().upper() for n in it.law_numbers if n and not is_bare_number(n)}
    for t in list(it.law_numbers) + list(it.law_names):
        out |= {m.upper() for m in _NUM.findall(t or "")}
    return {o.replace("ФЗ", "FZ") for o in out if len(o) >= 4}


def gold_index(economies: set[str] | None) -> tuple[dict, list[str]]:
    """economy -> list of (name_norm, core_norm, original_name, numbers)."""
    idx: dict[str, list] = {}
    used: list[str] = []
    for source in ("panel", "benchmark"):
        try:
            items = load_gold_items(source, economies=economies)
        except GoldSourceUnavailable as exc:
            print(f"[warn] gold source {source!r} unavailable: {exc}", file=sys.stderr)
            continue
        used.append(f"{source}: {len(items)} items")
        for it in items:
            nums = numbers(it)
            for nm in it.law_names:
                idx.setdefault(it.economy, []).append((norm(nm), core(nm), nm, nums))
    return idx, used


def _fragment(nt: str, name_n: str, core_n: str) -> bool:
    """The term is a large contiguous piece of one title ("Master Direction on Information
    Technology Governance" of a longer RBI title): at least three words (five CJK characters)
    and at least 60 % of the title's core."""
    if not nt or nt not in name_n or not core_n:
        return False
    big = len(nt) >= 5 if _CJK.search(nt) else len(nt.split()) >= 3
    return big and len(nt) >= 0.6 * len(core_n)


def source_terms(src: dict):
    for key, val in src.items():
        if key == "queries" or key.startswith("queries_p"):
            for t in val or []:
                yield key, t
        elif key == "queries_by_indicator":
            for ind, terms in (val or {}).items():
                for t in terms or []:
                    yield f"queries_by_indicator.{ind}", t


def _native_sources():
    """The native vocabulary of the other ten pillars (`query_terms_wide_i18n.py`), as if each
    economy that reads it had a source carrying it: the same rules hold for those terms."""
    from backend.rdtii.query_terms_i18n import ECONOMY_QUERY_LANG
    from backend.rdtii.query_terms_wide_i18n import WIDE_NATIVE_QUERY_TERMS
    for econ, lang in ECONOMY_QUERY_LANG.items():
        if lang in WIDE_NATIVE_QUERY_TERMS:
            yield {"economy": econ, "name": "native terms, other pillars", "adapter": "native",
                   "queries_by_indicator": WIDE_NATIVE_QUERY_TERMS[lang]}


def check(economies: set[str] | None = None) -> tuple[list[dict], int, list[str]]:
    idx, used = gold_index(economies)
    flags: list[dict] = []
    checked = 0
    for src in [*load_sources(), *_native_sources()]:
        econ = src.get("economy")
        if economies and econ not in economies:
            continue
        gold = idx.get(econ, [])
        for key, term in source_terms(src):
            checked += 1
            nt = norm(term)
            raw = (term or "").upper().replace("ФЗ", "FZ")
            hit = None
            for name_n, core_n, original, nums in gold:
                if len(name_n) >= 4 and (nt == name_n or name_n in nt):
                    hit = ("name", original)
                elif len(core_n) >= 4 and nt == core_n:
                    hit = ("core", original)
                elif _fragment(nt, name_n, core_n):
                    hit = ("title", original)
                elif any(n in raw for n in nums):
                    hit = ("number", original)
                if hit:
                    break
            if hit:
                flags.append({"economy": econ, "source": src.get("name", "?"),
                              "adapter": src.get("adapter"), "key": key, "term": term,
                              "rule": hit[0], "gold_name": hit[1]})
    return flags, checked, used


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--economies", nargs="*", help="two-letter codes (default: all)")
    ap.add_argument("--show-gold", action="store_true",
                    help="print the matched gold name (terminal only; never written to disk)")
    args = ap.parse_args()
    econ = {e.upper() for e in args.economies} if args.economies else None
    flags, checked, used = check(econ)
    print(f"gold sources: {'; '.join(used) or 'NONE'}")
    print(f"terms checked: {checked}")
    new = [f for f in flags if f["key"].startswith("queries_by_indicator")]
    old = [f for f in flags if not f["key"].startswith("queries_by_indicator")]
    for label, group in (("queries_by_indicator (per-indicator vocabulary)", new),
                         ("legacy pillar lists (switch-off baseline / web-search lanes)", old)):
        print(f"\n{label}: {len(group)} flagged")
        for f in group:
            extra = f"  <- {f['gold_name']}" if args.show_gold else ""
            print(f"  {f['economy']} {f['adapter']:<12} {f['key']:<28} {f['rule']:<6} "
                  f"{f['term']!r}{extra}")
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main())
