#!/usr/bin/env python3
"""Find an economy's laws on its official portals, download them, and split them into articles.
No language model, no key, no cost.

    python tools/collect_laws.py --economy MY --out outputs/laws
    python tools/collect_laws.py --economy TH --pillar 7 --out outputs/laws --discover-only
    python tools/collect_laws.py --files a.pdf b.html --economy ID --out outputs/laws   # own files

Writes three files under --out, one set per economy:

  <ECONOMY>_laws.csv          one row per law: title, number, kind of document, official address,
                              the search terms that found it, how its text divided (`split_state`),
                              how many units, and the stored original
  <ECONOMY>_provisions.jsonl  one line per article: law, article label, page, the exact wording
  <ECONOMY>_discovery.log     every search, with the ones a portal did not answer

`split_state` says how far to trust the units: "units" are the law's own numbered articles; "whole"
is a short text with no numbers; "passages" is a long text in which no numbering was found, cut by
length, so its labels are NOT citations; "not received" is a law whose file did not arrive.

A second run downloads nothing that is still in the cache. Nothing is ranked or judged here: a law
in the list was found by a search, which does not mean it answers an indicator.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

from backend.pipeline.fetch import pause_left  # noqa: E402
from backend.rdtii.selection import choose  # noqa: E402
from backend.schemas import DiscoveredDoc, Economy  # noqa: E402

LAW_COLUMNS = ["doc_id", "title", "law_number", "document_family", "source_url", "portal",
               "pillars", "found_by_terms", "amendment_date", "split_state", "units",
               "characters", "scanned", "local_file", "validity_note"]


RETRY_WAIT_S = 60.0


def discover(economy: Economy, pillars: list[int], log,
             only: list[str] | None = None) -> tuple[list[DiscoveredDoc], dict]:
    """(laws over the whole selection, {doc_id: pillars that found it})."""
    from backend.pipeline import discovery_unit, portal
    from backend.rdtii.selection import label
    found: dict[str, list[int]] = {}

    def each(pillar, inds, docs) -> None:
        for d in docs:
            if pillar not in found.setdefault(d.doc_id, []):
                found[d.doc_id].append(pillar)
        asked = portal.ledger().pages
        lost = {h: f"{m} of {a}" for h, (a, m) in asked.items() if m}
        what = label([pillar], [i.indicator_id for i in inds]) if inds else f"pillar {pillar}"
        print(f"{what}: {len({d.doc_id for d in docs})} laws"
              + (f"; searches not answered: {lost}" if lost else ""), flush=True)
        portal.open_ledger()
    portal.open_ledger()
    return discovery_unit.discover(economy, pillars, only, log=log, each=each), found


def own_files(economy: Economy, paths: list[str]) -> list[DiscoveredDoc]:
    kinds = {".pdf": "pdf_text", ".html": "html", ".htm": "html", ".docx": "docx", ".doc": "doc"}
    return [DiscoveredDoc(doc_id=Path(p).stem, economy=economy, title=Path(p).stem,
                          source_url=Path(p).resolve().as_uri(), portal="own file",
                          fmt=kinds.get(Path(p).suffix.lower(), "pdf_text"),
                          local_path=str(Path(p).resolve())) for p in paths]


def read(d: DiscoveredDoc, ocr) -> tuple[str, bool, list]:
    """(text, read by OCR, provisions). A law that fails is recorded, and the rest go on."""
    from backend.pipeline import volumes
    if not d.local_path and not volumes.fetch_body(d, log=lambda m: None).parts:
        d.split_state = "not received"
        return "", False, []
    text, metrics, provisions = volumes.read_document(d, ocr_provider=ocr)
    return text or "", metrics.used, provisions


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--economy", required=True, choices=[e.value for e in Economy])
    ap.add_argument("--pillar", type=int, nargs="+", default=None, help="default: 6 7")
    ap.add_argument("--indicator", nargs="+", default=None, metavar="ID",
                    help="single indicators, as 4.3 or P4-I3; beside --pillar they are added to it")
    ap.add_argument("--out", required=True)
    ap.add_argument("--discover-only", action="store_true", help="list the laws, download nothing")
    ap.add_argument("--files", nargs="+", help="split these files instead of searching")
    a = ap.parse_args(argv)
    economy, out = Economy(a.economy), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    with open(out / f"{a.economy}_discovery.log", "w", encoding="utf-8") as log:
        if a.files:
            docs, found = own_files(economy, a.files), {}
        else:
            pillars, only = choose(a.pillar or ([] if a.indicator else [6, 7]), a.indicator)
            docs, found = discover(economy, pillars,
                                   lambda m: (log.write(str(m) + "\n"), log.flush()), only)
    from backend.providers import get_ocr_provider
    ocr = None if a.discover_only else get_ocr_provider(economy=economy.value)
    states: dict[str, int] = {}
    total = 0
    with open(out / f"{a.economy}_laws.csv", "w", encoding="utf-8-sig", newline="") as lf, \
            open(out / f"{a.economy}_provisions.jsonl", "w", encoding="utf-8") as pf:
        rows = csv.DictWriter(lf, LAW_COLUMNS)
        rows.writeheader()
        # A law the portal did not hand over is asked for once more, after all the others: a
        # portal that is busy for twenty minutes cost Singapore three Acts (2026-12-31).
        queue, again, waited = [(n, d) for n, d in enumerate(docs, 1)], set(), False
        while queue:
            n, d = queue.pop(0)
            if d.doc_id in again and not waited:
                waited = True
                time.sleep(max([RETRY_WAIT_S] + [pause_left(x.source_url)
                                                 for x in [d, *(q for _, q in queue)]]))
            text, scanned, provisions = "", False, []
            if not a.discover_only:
                try:
                    text, scanned, provisions = read(d, ocr)
                except Exception as exc:  # noqa: BLE001 - one bad file must not end the collection
                    d.split_state = f"failed: {type(exc).__name__}"
                if d.split_state == "not received" and d.doc_id not in again:
                    again.add(d.doc_id)
                    queue.append((n, d))
                    print(f"[{n}/{len(docs)}] not received, to be asked again: "
                          f"{(d.law_name or d.title)[:80]}", flush=True)
                    continue
                print(f"[{n}/{len(docs)}] {d.split_state or '-'} {len(provisions)} units  "
                      f"{(d.law_name or d.title)[:80]}", flush=True)
            for p in provisions:
                pf.write(json.dumps({
                    "economy": a.economy, "doc_id": d.doc_id, "law_name": p.law_name,
                    "law_number": p.law_number, "article": p.article_section,
                    "location": p.location_ref, "text": p.verbatim_snippet,
                    "source_url": p.source_url}, ensure_ascii=False) + "\n")
            rows.writerow({
                "doc_id": d.doc_id, "title": d.law_name or d.title, "law_number": d.law_number,
                "document_family": d.document_family, "source_url": d.source_url,
                "portal": d.portal, "pillars": " ".join(map(str, found.get(d.doc_id, []))),
                "found_by_terms": "; ".join(d.found_by_terms), "amendment_date": d.amendment_date,
                "split_state": d.split_state, "units": len(provisions), "characters": len(text),
                "scanned": "yes" if scanned else "", "local_file": d.local_path,
                "validity_note": d.validity_note})
            lf.flush()
            pf.flush()
            states[d.split_state or "not read"] = states.get(d.split_state or "not read", 0) + 1
            total += len(provisions)
    print(f"{a.economy}: {len(docs)} laws {states}, {total} provisions -> {out}")
    return 0 if docs else 1


if __name__ == "__main__":
    raise SystemExit(main())
