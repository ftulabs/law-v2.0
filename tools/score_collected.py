#!/usr/bin/env python3
"""Of the items a benchmark cites, how many have their law among the laws `tools/collect_laws.py`
collected, and is the cited article one of its units? No grading, no model, no network.

    python tools/score_collected.py --dir outputs/diag --economies TH ID --out logs/diag

`--dir` holds one folder per pillar and economy: P<pillar>/<ECONOMY>/<ECONOMY>_laws.csv and
_provisions.jsonl. Each item falls in the first of these that is true:

  no law      none of the collected laws is the cited one
  no text     the law was found and its file did not arrive, or gave no units
  not split   its text was cut by length only, so no article can be cited
  no article  it is split into units and the cited article is not among them
  ready       the cited article is a unit; or the item names only a law, and the law has units

Printed: counts. The CSV under --out names the items, so keep it under logs/ (ignored by git).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from backend.eval.harness import label_section_key, section_key  # noqa: E402
from provision_scorecard import _same_provision  # noqa: E402
from stage_ledger import _ident, gold_key, load_gold_items, same_law  # noqa: E402

STATES = ["ready", "no article", "not split", "no text", "no law"]


def collected(folder: Path, economy: str) -> tuple[list[tuple[dict, dict]], dict[str, set]]:
    laws = []
    with open(folder / f"{economy}_laws.csv", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            laws.append((r, _ident([r["title"]], [r["law_number"]], [r["source_url"]], economy)))
    units: dict[str, set] = defaultdict(set)
    with open(folder / f"{economy}_provisions.jsonl", encoding="utf-8") as fh:
        for line in fh:
            u = json.loads(line)
            units[u["doc_id"]].add(u["article"])
    return laws, units


def state(item, laws, units) -> tuple[str, str]:
    key = gold_key(item)
    want = label_section_key(item.article) if item.level == "article" else None
    best = ("no law", "")
    for r, ident in laws:
        if not same_law(key, ident):
            continue
        got = units.get(r["doc_id"], set())
        if not got:
            s = "no text"
        elif want and any(_same_provision(section_key(a), want) for a in got):
            s = "ready"
        elif r["split_state"] == "passages":
            s = "not split"
        else:
            s = "no article" if want else "ready"
        if STATES.index(s) < STATES.index(best[0]):
            best = (s, r["title"])
    return best


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--economies", nargs="+", required=True)
    ap.add_argument("--pillars", nargs="+", type=int, default=[p for p in range(1, 13) if p not in (6, 7)])
    ap.add_argument("--splits", nargs="+", default=["dev", "pool", "heldout_pillar"])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    items = load_gold_items("benchmark", splits=a.splits, economies=a.economies, pillars=a.pillars)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    table: dict[tuple, Counter] = defaultdict(Counter)
    rows = []
    for p in a.pillars:
        for ec in a.economies:
            folder = Path(a.dir) / f"P{p}" / ec
            if not (folder / f"{ec}_provisions.jsonl").is_file():
                continue
            laws, units = collected(folder, ec)
            for it in items:
                if it.economy == ec and it.indicator_id.startswith(f"P{p}-"):
                    s, title = state(it, laws, units)
                    absence = gold_key(it)["kind"] == "absence"
                    table[(p, ec)][s] += 1
                    rows.append({"pillar": p, "economy": ec, "indicator": it.indicator_id,
                                 "item_id": it.item_id, "law": it.law_names[0] if it.law_names else "",
                                 "article": it.article or "", "absence": absence, "state": s,
                                 "found_as": title})
            table[(p, ec)]["laws"] = len(laws)
    if rows:
        with open(out / "items.csv", "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    print("| pillar | economy | laws collected | items | " + " | ".join(STATES) + " |")
    total: Counter = Counter()
    for (p, ec), c in sorted(table.items()):
        n = sum(c[s] for s in STATES)
        total.update({s: c[s] for s in STATES})
        print(f"| {p} | {ec} | {c['laws']} | {n} | " + " | ".join(str(c[s]) for s in STATES) + " |")
    print(f"| all | | | {sum(total.values())} | " + " | ".join(str(total[s]) for s in STATES) + " |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
