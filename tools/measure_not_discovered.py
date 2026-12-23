"""Of the items a past run never discovered, how many does discovery reach NOW, and can their
passage be cited? No grading, no LLM.

    python tools/measure_not_discovered.py --ledger logs/rt_1222/stage_ledger_*.csv \
        --economies TH IN --out logs/measure_not_discovered

    --discover   run `discovery.discover_live` (shipped configuration, pillars 6 and 7) and store
                 the documents under --out; without it the stored documents are read again
    --kept       the opposite question: of ALL measure items whose law the --base documents held,
                 how many do the present documents still hold (a wider search ranks differently,
                 and a law it pushes out is a loss)
    --base DIR   documents of an earlier configuration, stored the same way or as a run's JSON, to
                 count the items its documents already held under the ledger's present matching

The items are the ledger rows with `run_side == law_not_in_run_docs`, measures only. For each:

  discovered   a returned document IS the cited law (the ledger's own `gold_key` / `same_law`)
  units        that document was downloaded and split into its own numbered units
               (`DiscoveredDoc.split_state`), so a row resting on it can cite something
  article      … and one of those units is the cited article. Only for items that name one
  text         … and the analysts' passage stands in one unit. Only where the build anchored it

An item counts as RECOVERED when it is discovered and split, and its article (or passage) is there
whenever the item gives one. For an item naming only a law, that says a citable text of the law is
in hand, not that the right provision would be chosen: that needs a graded run.

Benchmark rows are read at run time from the private repository; the CSV this writes names them,
so --out belongs under logs/ (ignored by git). The summary printed is counts only.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from backend.eval.gold_items import benchmark_dir, load_gold_items  # noqa: E402
from backend.eval.harness import label_section_key, section_key  # noqa: E402
from backend.schemas import DiscoveredDoc, Economy  # noqa: E402
from provision_scorecard import _same_provision  # noqa: E402
from stage_ledger import _ident, gold_key, same_law  # noqa: E402


def lost_items(ledgers: list[str], economies: set[str]) -> list[str]:
    """Item ids never discovered, from the newest ledger row of each item."""
    newest: dict[str, dict] = {}
    for f in sorted(ledgers):
        with open(f, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                newest[r["item_id"]] = r
    return [i for i, r in newest.items()
            if r["run_side"] == "law_not_in_run_docs" and r["kind"] != "absence"
            and r["stage"] not in ("hit", "wrong_indicator", "graded_away")
            and r["economy"] in economies]


def spans() -> dict[str, str]:
    p = benchmark_dir() / "items_anchored.csv"
    if not p.is_file():
        return {}
    with open(p, encoding="utf-8-sig", newline="") as fh:
        return {r["item_id"]: r["gold_text_span"] for r in csv.DictReader(fh)
                if (r.get("gold_text_span") or "").strip()}


def flat(text: str) -> str:
    """Letters and digits only: a PDF's line breaks and spacing are not the law's."""
    # Thai sara am is two marks, and the benchmark's own text layer lost the first one ("จ า")
    t = unicodedata.normalize("NFKC", text or "").casefold().replace("\u0e4d", "")
    return "".join(c for c in t if c.isalnum() or unicodedata.category(c).startswith("M"))


def discover(economy: str, out: Path) -> None:
    from backend.pipeline import discovery, portal
    for pillar in (6, 7):
        portal.open_ledger()
        with open(out / f"{economy}-P{pillar}.log", "w", encoding="utf-8") as log:
            docs = discovery.discover_live(Economy(economy), pillar,
                                           log=lambda m: (log.write(m + "\n"), log.flush()))
        (out / f"{economy}-P{pillar}.json").write_text(
            json.dumps([d.model_dump(mode="json") for d in docs], ensure_ascii=False),
            encoding="utf-8")
        asked = portal.ledger().pages
        print(f"{economy} pillar {pillar}: {len(docs)} documents; "
              f"{sum(a for a, _ in asked.values())} searches, "
              f"{sum(m for _, m in asked.values())} unanswered", flush=True)


def stored(economy: str, folder: Path) -> list[DiscoveredDoc]:
    docs: dict[str, DiscoveredDoc] = {}
    files = sorted(folder.glob(f"{economy}-P*.json"))
    if not files:
        runs = sorted(folder.glob(f"{economy}_P67_*.json"))
        files = runs[-1:]
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        rows = data["run"]["documents"] if isinstance(data, dict) else data
        for r in rows:
            r["raw_text"] = None
            d = DiscoveredDoc(**r)
            docs.setdefault(d.doc_id, d)
    return list(docs.values())


def identity(d: DiscoveredDoc) -> dict:
    return _ident([d.title, d.law_name], [d.law_number], [d.source_url], d.economy.value)


_TEXT: dict[str, tuple[DiscoveredDoc, list]] = {}


def split(d: DiscoveredDoc) -> tuple[DiscoveredDoc, list]:
    """The document's provisions, through the pipeline's own fetch, OCR and splitter."""
    if d.doc_id not in _TEXT:
        from backend.pipeline.extraction import extract_provisions
        from backend.pipeline.fetch import fetch_to_cache
        from backend.pipeline.ocr import get_document_text
        from backend.providers import get_ocr_provider
        provs: list = []
        if d.document_family is None:            # stored by a configuration without the field
            d = DiscoveredDoc(**d.model_dump())
        got = fetch_to_cache(d.source_url, log=lambda m: None)
        if got is None:
            d.split_state = "not received"
        else:
            d.local_path, d.fmt = got.local_path, got.fmt
            text, metrics = get_document_text(
                d, ocr_provider=get_ocr_provider(economy=d.economy.value))
            provs = extract_provisions(d, text, metrics)
        _TEXT[d.doc_id] = (d, provs)
    return _TEXT[d.doc_id]


def judge(item, docs: list[DiscoveredDoc], span: str | None, extract: bool) -> dict:
    key = gold_key(item)
    hits = [(d, how) for d in docs if (how := same_law(key, identity(d)))]
    best = {"discovered": bool(hits), "how": hits[0][1] if hits else "", "document": "",
            "family": "", "split": "", "provisions": 0, "article": "", "text": ""}
    if hits:
        best |= {"document": hits[0][0].title, "family": hits[0][0].document_family or ""}
    want = label_section_key(item.article) if item.level == "article" else None
    score = -1
    for d, how in hits if extract else []:
        d, provs = split(d)
        row = {"discovered": True, "how": how, "document": d.title,
               "family": d.document_family or "", "split": d.split_state or "",
               "provisions": len(provs), "article": "", "text": ""}
        if want:
            row["article"] = "yes" if any(
                _same_provision(section_key(p.article_section), want) for p in provs) else "no"
        if span:
            s = flat(span)
            row["text"] = "yes" if any(s in flat(p.verbatim_snippet) for p in provs) else "no"
        got = (d.split_state == "units") + (row["article"] == "yes") + (row["text"] == "yes")
        if got > score:
            score, best = got, row
    best["recovered"] = (best["split"] == "units"
                         and "no" not in ((best["text"],) if best["text"] == "yes"
                                          else (best["article"], best["text"])))
    return best


def kept(economies: list[str], split_name: str, base: Path, out: Path) -> int:
    """Print, per economy, the items whose law --base held and those the new documents lost."""
    items = [i for i in load_gold_items(source="benchmark", splits=[split_name], pillars=(6, 7))
             if i.kind != "absence"]
    print("| economy | held before | still held | lost |")
    for ec in economies:
        was, now = stored(ec, base), stored(ec, out)
        held = [i for i in items if i.economy == ec and judge(i, was, None, False)["discovered"]]
        lost = [i for i in held if not judge(i, now, None, False)["discovered"]]
        print(f"| {ec} | {len(held)} | {len(held) - len(lost)} | {len(lost)} |")
        for name in sorted({(i.indicator_id, i.law_names[0]) for i in lost}):
            print("    lost:", *name, file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ledger", nargs="+", default=[])
    ap.add_argument("--economies", nargs="+", required=True)
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--no-extract", action="store_true")
    ap.add_argument("--base", default=None)
    ap.add_argument("--kept", action="store_true")
    ap.add_argument("--split", default="dev")
    ap.add_argument("--out", default="logs/measure_not_discovered")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.kept:
        return kept(a.economies, a.split, Path(a.base), out)
    ids = set(lost_items([f for g in a.ledger for f in glob.glob(g)], set(a.economies)))
    items = [i for i in load_gold_items(source="benchmark", splits=[a.split]) if i.item_id in ids]
    texts = spans()
    rows, total = [], defaultdict(Counter)
    for ec in a.economies:
        mine = [i for i in items if i.economy == ec]
        if a.discover:
            discover(ec, out)
        now = stored(ec, out)
        before = stored(ec, Path(a.base)) if a.base else []
        for i in mine:
            r = judge(i, now, texts.get(i.item_id), not a.no_extract)
            held = bool(before) and judge(i, before, None, False)["discovered"]
            rows.append({"item_id": i.item_id, "economy": ec, "indicator": i.indicator_id,
                         "law": i.law_names[0] if i.law_names else "", "cited": i.article,
                         "held_before": held, **r})
            t = total[ec]
            t["items"] += 1
            t["held before"] += held
            t["discovered"] += r["discovered"]
            t["units"] += r["split"] == "units"
            t["article asked"] += r["article"] != ""
            t["article there"] += r["article"] == "yes"
            t["text asked"] += r["text"] != ""
            t["text there"] += r["text"] == "yes"
            t["recovered"] += r["recovered"]
        with open(out / "items.csv", "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    cols = ["items", "held before", "discovered", "units", "article asked", "article there",
            "text asked", "text there", "recovered"]
    print("| economy | " + " | ".join(cols) + " |")
    for ec in [*a.economies, "ALL"]:
        t = total[ec] if ec != "ALL" else sum(total.values(), Counter())
        print(f"| {ec} | " + " | ".join(str(t[c]) for c in cols) + " |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
