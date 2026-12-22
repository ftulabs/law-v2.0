#!/usr/bin/env python3
"""Can a reviewer check every quote on the published page? Counted row by row, as the pane sees it.

    python tools/quote_coverage.py outputs/rt_0930 outputs/rt_1222           # run folders
    python tools/quote_coverage.py --latest outputs/demo/veritrade_demo.db   # what the demo shows

For each result row that cites a document it asks `frontend.original.load`, the function behind
the "Check the quote" pane, and counts the answer: exact / normalised / approximate / not found /
no original, with the reason. "leaves out" is the part of "approximate" whose quote is missing
words of the law that stand between its own words. `--detail FILE` writes one JSON line per row.

No model is called and nothing is fetched. Answers are kept by the pane's own cache.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
STATES = ["exact", "normalised", "approximate", "leaves out", "not found", "no original"]


def _row(d: dict, economy: str) -> SimpleNamespace:
    ocr = d.get("ocr_quality") or d.get("ocr") or {}
    return SimpleNamespace(
        economy=economy, law_name=d["law_name"], verbatim_snippet=d["verbatim_snippet"],
        source_url=d.get("source_url") or "", source_pdf_path=d.get("source_pdf_path"),
        location_ref=d.get("location_reference") or d.get("location_ref"),
        article=d.get("article_section"), ocr=SimpleNamespace(used=bool(ocr.get("used"))))


def rows_of(target: Path, latest: bool) -> dict[str, list]:
    """{economy: rows}. A folder gives its newest run per economy; a database likewise."""
    from backend import run_reach
    from backend.schemas import PLACEHOLDER_LAW_NAMES
    run_reach.refuse_set_aside(target)
    out: dict[str, list] = {}
    if latest:
        import sqlite3
        c = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)
        newest = {}
        invalid = run_reach.set_aside_runs(target.parent)
        for rid, ec in c.execute("select run_id, economy from runs order by started_at"):
            if rid not in invalid:
                newest[ec] = rid
        for ec, rid in newest.items():
            out[ec] = [_row(json.loads(j), ec) for (j,) in c.execute(
                "select mapping_json from mappings where run_id=?", (rid,))]
    else:
        newest = {}
        for f in sorted(target.glob("??_P67_*.json")):
            if not f.name.endswith("_calls.json"):
                newest[f.name[:2]] = f
        for ec, f in newest.items():
            out[ec] = [_row(d, ec) for d in json.loads(f.read_text(encoding="utf-8"))["mappings"]]
    return {ec: [m for m in ms if m.law_name not in PLACEHOLDER_LAW_NAMES] for ec, ms in out.items()}


def check(m) -> dict:
    from frontend import original
    a = original.load(m)
    fmt = {"pdf": "scanned PDF" if a.get("scanned") else "PDF", "html": "web page"}.get(a["kind"], "none")
    if a["kind"] is None:
        state, why = "no original", a["why"]
    else:
        state = {"not_found": "not found"}.get(a["status"], a["status"])
        why = a["detail"] if state in ("approximate", "not found") else ""
        if "leaves out" in a["title"]:
            state = "leaves out"
    return {"economy": m.economy, "format": fmt, "state": state, "why": why, "law": m.law_name,
            "article": m.article, "file": m.source_pdf_path, "url": m.source_url,
            "quote": m.verbatim_snippet}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("targets", nargs="+")
    ap.add_argument("--latest", action="store_true", help="targets are databases")
    ap.add_argument("--economies", nargs="*")
    ap.add_argument("--detail")
    ap.add_argument("--jobs", type=int, default=2)
    a = ap.parse_args()
    from backend.console import enable_utf8_stdio
    enable_utf8_stdio()
    sink = open(a.detail, "w", encoding="utf-8") if a.detail else None
    for t in a.targets:
        table, why = defaultdict(Counter), Counter()
        for ec, ms in sorted(rows_of(Path(t), a.latest).items()):
            if a.economies and ec not in a.economies:
                continue
            with ThreadPoolExecutor(a.jobs) as ex:
                for r in ex.map(check, ms):
                    table[(ec, r["format"])][r["state"]] += 1
                    if r["state"] == "no original":
                        why[(ec, r["why"])] += 1
                    if sink:
                        sink.write(json.dumps(dict(r, target=t), ensure_ascii=False) + "\n")
        print(f"\n## {t}\n\n| economy | format | rows | on disk | " + " | ".join(STATES) + " |\n"
              + "|---" * (len(STATES) + 4) + "|")
        total = Counter()
        for (ec, fmt), c in sorted(table.items()):
            n = sum(c.values())
            total.update(c)
            print(f"| {ec} | {fmt} | {n} | {n - c['no original']} | "
                  + " | ".join(str(c[s]) for s in STATES) + " |")
        n = sum(total.values())
        print(f"| all | | {n} | {n - total['no original']} | "
              + " | ".join(str(total[s]) for s in STATES) + " |\n")
        for (ec, w), k in sorted(why.items()):
            print(f"- {ec}, {k} rows without an original: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
