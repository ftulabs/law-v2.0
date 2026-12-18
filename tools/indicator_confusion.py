#!/usr/bin/env python3
"""Wrong-indicator diagnosis and a grader regression set built from it.

The stage ledger (`tools/stage_ledger.py`) files a gold item as `wrong_indicator` when the run
exported its law (+ article) under some OTHER indicator. This tool answers what that number is
made of, and measures prompt / legal-test changes against a fixed set of (provision, indicator)
pairs on the development grader.

    python tools/indicator_confusion.py diagnose --ledger logs/stage_ledger_benchmark-dev_<ts>.csv
    python tools/indicator_confusion.py build    --ledger …            # writes logs/indicator_confusion/set.jsonl
    python tools/indicator_confusion.py grade    --config v1 --rep 1   # grades the set on the local grader
    python tools/indicator_confusion.py report                         # every graded config side by side

NOTHING FROM THE GOLD SOURCE IS STORED IN THE REPOSITORY. The set is rebuilt at runtime from the
ledger CSV, the run JSON traces under `outputs/` and `gold_items.load_gold_items`, and written
under `logs/` (gitignored). Code, tests and docs never carry a gold provision or its label.

How a gold item becomes an expected verdict. The benchmark records a FINDING per cited article,
and for most indicators the article is cited either as the measure (`restriction`) or as the
nearest text showing there is none (`no_restriction` — e.g. a conditional-transfer article cited
under 6.1 to show there is no ban). Our grader answers "does this provision satisfy the
indicator's legal test", so:
  * 6.1–6.4, 7.3–7.5:  restriction → TRUE,   no_restriction → FALSE
  * 7.1, 7.2 (scored inverted — a framework EXISTING scores 0):
                       no_restriction → TRUE,  restriction → not used (the article may be the
                       stray clause of a non-dedicated framework, which our test also records)

HARD LIMITS on the self-hosted grader, enforced by `bench_local_grader.Guard`: ≤16 concurrent
requests, a persistent request ledger with a budget (default 1,500 for this tool, counted across
invocations in `logs/indicator_confusion/ledger.jsonl`), and the FIRST refused connection or
timeout stops everything — no retries — and leaves `logs/indicator_confusion/STOPPED`, which
blocks every later `grade` until a person deletes it. It never calls a paid API: requests go to
`LOCAL_LLM_BASE_URL` through `bench_local_grader.make_client`.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.eval.gold_items import load_gold_items                    # noqa: E402
from backend.rdtii import get_indicators                               # noqa: E402
from backend.schemas import Provision                                  # noqa: E402
from tools import stage_ledger as sl                                   # noqa: E402

OUT = ROOT / "logs" / "indicator_confusion"
RUN_DIR = ROOT / "outputs" / "rt_0930"
INVERTED = {"P7-I1", "P7-I2"}
NINE = [i.indicator_id for p in (6, 7) for i in get_indicators(p)]
DEFAULT_BUDGET = 1500
STOP_FILE = OUT / "STOPPED"
MAX_CONCURRENCY = 16


# ───────────────────────── loading ─────────────────────────
def expected_verdict(indicator: str, finding: str) -> bool | None:
    """What OUR grader should answer for a gold-cited article (see module docstring)."""
    if indicator in INVERTED:
        return True if finding == "no_restriction" else None
    if finding == "restriction":
        return True
    if finding == "no_restriction":
        return False
    return None


def load_run_mappings(econ: str) -> list[dict]:
    """Every mapping row the run's JSON holds (accepted and quarantined), with its identity."""
    runs = sl.find_runs([econ], [str(RUN_DIR)])
    if econ not in runs or not runs[econ][1]:
        return []
    with open(runs[econ][1], encoding="utf-8") as f:
        j = json.load(f)
    out = []
    for m in j.get("mappings") or []:
        if not m.get("provision_id") or not m.get("verbatim_snippet"):
            continue
        r = sl._row(m.get("indicator_id") or "", m.get("law_name") or "", m.get("law_number") or "",
                    m.get("article_section") or "", m.get("source_url") or "", econ=econ)
        r.update(m=m, status=m.get("review_status") or "")
        out.append(r)
    return out


def load_all(ledger: Path):
    rows = list(csv.DictReader(open(ledger, encoding="utf-8-sig")))
    dev = {it.item_id: it for it in load_gold_items("benchmark", splits=["dev"], pillars=[6, 7])}
    every = load_gold_items("benchmark", pillars=[6, 7])            # all splits: multi-label check
    econs = sorted({r["economy"] for r in rows})
    maps = {e: load_run_mappings(e) for e in econs}
    return rows, dev, every, maps


def key_lists(every, econ: str, k: dict, indicator: str) -> str:
    """Does the key (any split) cite this law+article — or the whole law — under `indicator`?
    Returns 'article', 'law' or ''. Only items whose finding makes the indicator TRUE count."""
    best = ""
    for it in every:
        if it.economy != econ or it.indicator_id != indicator:
            continue
        if expected_verdict(it.indicator_id, it.finding) is not True:
            continue
        gk = sl.gold_key(it)
        if not sl.same_law(gk, k):
            continue
        if it.level == "law":
            best = best or "law"
        elif k.get("section") and sl._same_provision(k["section"], gk["section"]):
            return "article"
    return best


def law_cited_under(every, econ: str, k: dict, indicator: str) -> bool:
    """Does the key cite this LAW under `indicator` at all (any article, any finding)? For the
    framework indicators 7.1/7.2 that is what matters: any provision of the framework law IS
    the framework (legal expert Q-A6), so no provision of a cited law can be a negative there."""
    for it in every:
        if it.economy == econ and it.indicator_id == indicator and sl.same_law(sl.gold_key(it), k):
            return True
    return False


def load_exclusions() -> dict[tuple[str, str], str]:
    """(item_id, indicator[, article_section]) → reason, from the local `exclude.tsv` written
    while reading cases: gold items that look miscoded or contradict a rule the legal tests
    state on purpose. A 4th column narrows the exclusion to one of our provisions."""
    p = OUT / "exclude.tsv"
    out = {}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                parts = line.split("\t")
                key = (parts[0], parts[1]) + ((parts[3],) if len(parts) > 3 and parts[3] else ())
                out[key] = parts[2] if len(parts) > 2 else ""
    return out


def _excluded(excl, item_id: str, indicator: str, article_section: str) -> bool:
    return (item_id, indicator) in excl or (item_id, indicator, article_section) in excl


def _negative_ok(every, econ: str, x: dict, y: str) -> bool:
    k = _ident_of_mapping(x)
    if key_lists(every, econ, k, y):
        return False
    if y in INVERTED and law_cited_under(every, econ, k, y):
        return False
    return True


def _ident_of_mapping(r: dict) -> dict:
    return {kk: r[kk] for kk in ("names", "nums", "plain", "act_nos", "urls", "inst")} | {
        "section": r["section"], "level": "article"}


# ───────────────────────── diagnose ─────────────────────────
def classify(row: dict, it, maps: list[dict], every) -> dict:
    """Mechanical pre-classification of one wrong_indicator item; reading decides the rest."""
    k = sl.gold_key(it)
    exported = [r for r in maps if r["status"] != "quarantined"]
    same = [r for r in exported if sl._covers(k, r["section"]) and sl.same_law(k, r)]
    filed = sorted({r["indicator"] for r in same})
    exp = expected_verdict(it.indicator_id, it.finding)
    out = {"item_id": it.item_id, "economy": it.economy, "gold": it.indicator_id,
           "level": it.level, "finding": it.finding, "expected": exp, "law": it.law_names[0],
           "article": it.article, "filed": filed, "rows": same}
    if exp is False:
        out["cause"] = "d:absence"          # the key cites it to show the measure is ABSENT
    elif exp is None:
        out["cause"] = "d:inverted-restriction"
    elif it.level == "law":
        out["cause"] = "d:law-level"        # the law was found; which provision is the gold one is unknown
    else:
        multi = {f: key_lists(every, it.economy, _ident_of_mapping(r), f)
                 for r in same for f in [r["indicator"]]}
        out["key_also"] = {f: v for f, v in multi.items() if v}
        out["cause"] = "a:multi-label" if out["key_also"] else "read"
    return out


def cmd_diagnose(a) -> int:
    rows, dev, every, maps = load_all(Path(a.ledger))
    wrong = [r for r in rows if r["stage"] == "wrong_indicator"]
    hits = [r for r in rows if r["stage"] == "hit"]
    cases = [classify(r, dev[r["item_id"]], maps[r["economy"]], every) for r in wrong]
    OUT.mkdir(parents=True, exist_ok=True)

    conf = collections.Counter()
    conf_e = collections.defaultdict(collections.Counter)
    for c in cases:
        for f in c["filed"] or ["?"]:
            conf[(c["gold"], f)] += 1
            conf_e[c["economy"]][(c["gold"], f)] += 1
    lines = ["# Wrong-indicator diagnosis", "", f"ledger: `{a.ledger}` — {len(wrong)} items", "",
             "## Confusion (gold → filed as; an item filed under several counts once per filing)",
             "", "| gold \\ filed | " + " | ".join(NINE) + " |", "|---" * 10 + "|"]
    for g in NINE:
        lines.append(f"| {g} | " + " | ".join(str(conf[(g, f)] or "") for f in NINE) + " |")
    lines += ["", "### per economy", ""]
    for e in sorted(conf_e):
        lines.append(f"- {e}: " + ", ".join(f"{g}→{f}×{n}" for (g, f), n in sorted(conf_e[e].items())))
    cause = collections.Counter(c["cause"] for c in cases)
    lines += ["", "## Mechanical pre-classification", ""] + [f"- {k}: {v}" for k, v in cause.most_common()]
    absent_hits = [r for r in hits if expected_verdict(r["indicator"], r["finding"]) is False]
    lines += ["", f"Hits whose gold finding is an ABSENCE (we filed the article under an indicator "
              f"the key says it does NOT meet, and the ledger counts it as a hit): {len(absent_hits)} "
              f"of {len(hits)}", ""]
    lines += ["## Cases", ""]
    for c in cases:
        lines.append(f"### {c['item_id']} {c['economy']} gold={c['gold']} ({c['level']}, "
                     f"{c['finding']}) filed={','.join(c['filed'])} cause={c['cause']}"
                     + (f" key_also={c.get('key_also')}" if c.get("key_also") else ""))
        lines.append(f"law: {c['law']} · art {c['article']}")
        seen = set()
        for r in c["rows"]:
            m = r["m"]
            if (m["provision_id"], m["indicator_id"]) in seen:
                continue
            seen.add((m["provision_id"], m["indicator_id"]))
            lines.append(f"- filed {m['indicator_id']} | {m['law_name'][:70]} | {m['article_section']} "
                         f"| conf {m.get('confidence_score')} | {m.get('review_status')}")
            lines.append(f"  - rationale: {(m.get('mapping_rationale') or '')[:400]}")
            if c["level"] == "article":
                lines.append(f"  - snippet: {m['verbatim_snippet'][:a.chars]}")
        lines.append("")
    p = OUT / "diagnosis.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:40]))
    print(f"\nwrote {p}")
    return 0


# ───────────────────────── regression set ─────────────────────────
def _pair(m: dict, indicator: str, expected: bool, origin: str, item_id: str, econ: str) -> dict:
    prov = {"provision_id": m["provision_id"], "doc_id": m["provision_id"].split("#")[0],
            "economy": econ, "law_name": m["law_name"], "law_number": m.get("law_number"),
            "article_section": m["article_section"], "verbatim_snippet": m["verbatim_snippet"],
            "source_url": m["source_url"], "location_ref": m.get("location_reference")}
    return {"pid": f"{m['provision_id']}|{indicator}", "economy": econ, "indicator_id": indicator,
            "expected": expected, "origin": origin, "item_id": item_id, "provision": prov,
            "filed_as": m["indicator_id"]}


def cmd_build(a) -> int:
    rows, dev, every, maps = load_all(Path(a.ledger))
    rng = random.Random(a.seed)
    pairs: dict[str, dict] = {}
    excl = load_exclusions()
    dropped = collections.Counter()

    def add(p):
        if _excluded(excl, p["item_id"], p["indicator_id"], p["provision"]["article_section"]):
            dropped["excluded"] += 1
            return
        # One verdict per (provision, indicator). A conflict (the key says TRUE for one article
        # and FALSE for its sibling clause in the same provision) drops the pair — a set that
        # asserts both cannot score anyone.
        old = pairs.get(p["pid"])
        if old is None:
            pairs[p["pid"]] = p
        elif old["expected"] != p["expected"]:
            old["conflict"] = True

    for r in rows:
        if r["stage"] not in ("hit", "wrong_indicator"):
            continue
        it = dev[r["item_id"]]
        exp = expected_verdict(it.indicator_id, it.finding)
        if exp is None:
            continue
        k = sl.gold_key(it)
        exported = [x for x in maps[it.economy] if x["status"] != "quarantined"]
        same = [x for x in exported if sl._covers(k, x["section"]) and sl.same_law(k, x)]
        if it.level == "law":
            # A law-level citation names no provision; only the framework indicators — where the
            # key means "every provision of the framework" — give a usable pair, and only from a
            # row we filed under that same indicator.
            if not (r["stage"] == "hit" and it.indicator_id in INVERTED):
                continue
            same = [x for x in same if x["indicator"] == it.indicator_id]
            rng.shuffle(same)
            same = same[:2]
        by_prov = {x["m"]["provision_id"]: x for x in same}
        for x in by_prov.values():
            m = x["m"]
            origin = ("hit" if r["stage"] == "hit" else "wrong") + (":law" if it.level == "law" else "")
            add(_pair(m, it.indicator_id, exp, origin, it.item_id, it.economy))
            if r["stage"] == "wrong_indicator" and it.level == "article":
                # the indicator(s) it was filed under, where the key does not ALSO list it
                for y in sorted({z["indicator"] for z in same if z["m"]["provision_id"] == m["provision_id"]}):
                    if y == it.indicator_id or not _negative_ok(every, it.economy, x, y):
                        continue
                    add(_pair(m, y, False, "wrong:filed", it.item_id, it.economy))
    # Sibling-swap hard negatives: a positive provision under the sibling it is most often
    # confused with, where the key does not list it there. 7.1 negatives only from laws the key
    # never cites under 7.1 (any provision of a data-protection law IS the 7.1 framework).
    confusable = {"P6-I1": ["P6-I4", "P6-I2"], "P6-I2": ["P7-I3", "P6-I3", "P6-I1"], "P6-I3": ["P6-I2"],
                  "P6-I4": ["P6-I1"], "P7-I2": ["P7-I1", "P7-I5"], "P7-I3": ["P6-I2"],
                  "P7-I4": ["P7-I2", "P7-I1"], "P7-I5": ["P7-I2", "P7-I1"], "P7-I1": ["P7-I4"]}
    pos = [p for p in pairs.values() if p["expected"] and not p.get("conflict")]
    rng.shuffle(pos)
    neg_add = collections.Counter()
    for p in pos:
        for y in confusable.get(p["indicator_id"], []):
            pid = f"{p['provision']['provision_id']}|{y}"
            if pid in pairs or neg_add[y] >= a.swap_per_indicator:
                continue
            x = next(z for z in maps[p["economy"]] if z["m"]["provision_id"] == p["provision"]["provision_id"])
            if not _negative_ok(every, p["economy"], x, y) or _excluded(
                    excl, p["item_id"], y, p["provision"]["article_section"]):
                continue
            q = dict(p, pid=pid, indicator_id=y, expected=False, origin="swap")
            pairs[pid] = q
            neg_add[y] += 1
            break
    out = [p for p in pairs.values() if not p.get("conflict")]
    # Cap positives per indicator so no single indicator (7.1 enumerates whole Acts) dominates.
    by = collections.defaultdict(list)
    for p in out:
        by[(p["indicator_id"], p["expected"])].append(p)
    final = []
    for (ind, exp), lst in sorted(by.items()):
        rng.shuffle(lst)
        lst.sort(key=lambda p: p["origin"].startswith("hit"))   # wrong-indicator cases first
        cap = a.cap_pos if exp else a.cap_neg
        # keep economy spread: round-robin by economy
        per_e = collections.defaultdict(list)
        for p in lst:
            per_e[p["economy"]].append(p)
        picked = []
        while len(picked) < cap and any(per_e.values()):
            for e in sorted(per_e):
                if per_e[e] and len(picked) < cap:
                    picked.append(per_e[e].pop(0))
        final += picked
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "set.jsonl", "w", encoding="utf-8") as f:
        for p in sorted(final, key=lambda p: p["pid"]):
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    comp = collections.Counter((p["indicator_id"], p["expected"]) for p in final)
    print(f"{len(final)} pairs (conflicts dropped: {sum(1 for p in pairs.values() if p.get('conflict'))}, "
          f"excluded after reading: {dropped['excluded']})")
    for ind in NINE:
        print(f"  {ind}: +{comp[(ind, True)]} / -{comp[(ind, False)]}")
    print("  economies:", dict(collections.Counter(p["economy"] for p in final)))
    print("  origins:", dict(collections.Counter(p["origin"] for p in final)))
    print(f"wrote {OUT / 'set.jsonl'}")
    return 0


# ───────────────────────── grading ─────────────────────────
def load_set() -> list[dict]:
    with open(OUT / "set.jsonl", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def verdict(g: dict) -> bool | None:
    if not g or g.get("_parse_error"):
        return None
    from backend.pipeline.mapping import _relevant
    return bool(_relevant(g))


def cmd_grade(a) -> int:
    from tools.bench_local_grader import Guard, grade_call, make_client
    from concurrent.futures import ThreadPoolExecutor
    from backend.pipeline import mapping
    from backend.rdtii import get_indicator

    if a.config:
        os.environ["GRADER_PROMPT_VERSION"] = a.config
    ver = mapping.grader_prompt_version()
    system = mapping.grading_system(ver)
    if STOP_FILE.exists():
        # A refused connection ends the PACKAGE, not just the process that saw it: a shell loop
        # over configs kept sending after the first refusal on 2026-12-19. Delete the file by
        # hand once the host's owner says it is safe.
        print(f"[STOP] {STOP_FILE} exists: {STOP_FILE.read_text(encoding='utf-8').strip()}")
        return 2
    items = load_set()
    path = OUT / f"grade_{ver}_rep{a.rep}.jsonl"
    # A pair already graded under this exact config and repetition (an earlier, larger or
    # smaller version of the set) is not sent again: same prompt, temperature 0.
    prior = {}
    if path.is_file():
        for l in open(path, encoding="utf-8"):
            r = json.loads(l)
            if r.get("verdict") is not None:
                prior[r["pid"]] = r
    todo = [it for it in items if it["pid"] not in prior]
    guard = Guard(OUT, a.budget)
    if guard.used + len(todo) > a.budget:
        print(f"[STOP] budget: {guard.used} used + {len(todo)} needed > {a.budget}")
        return 2
    client = make_client()
    conc = min(a.concurrency, MAX_CONCURRENCY)

    def one(it):
        ind = get_indicator(it["indicator_id"])
        user = mapping._user_prompt(ind, Provision.model_validate(it["provision"]))
        res = grade_call(client, guard, system, user, f"{ver}#{a.rep}")
        g = res.get("graded")
        return {"pid": it["pid"], "indicator_id": it["indicator_id"], "expected": it["expected"],
                "economy": it["economy"], "origin": it["origin"], "verdict": verdict(g),
                "better_sibling": (g or {}).get("better_sibling"),
                "satisfies": (g or {}).get("satisfies_target"),
                "rationale": (g or {}).get("rationale"), "error": res.get("error"),
                "skipped": res.get("skipped", False), "latency": res.get("latency")}

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=conc) as ex:
        fresh = {r["pid"]: r for r in ex.map(one, todo)}
    res = [prior.get(it["pid"]) or fresh[it["pid"]] for it in items]
    with open(path, "w", encoding="utf-8") as f:
        for r in res:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if guard.stop.is_set():
        STOP_FILE.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {guard.stop_reason}\n",
                             encoding="utf-8")
    bad = sum(1 for r in res if r["verdict"] is None)
    print(f"{ver} rep{a.rep}: {len(res)} items ({len(todo)} sent, {len(res) - len(todo)} reused) "
          f"in {time.time()-t0:.0f}s, {bad} failed/skipped; "
          f"ledger {guard.used}/{a.budget}" + (f"; STOPPED: {guard.stop_reason}" if guard.stop.is_set() else ""))
    _print_scores([path])
    return 1 if guard.stop.is_set() else 0


def _score(path: Path) -> dict:
    res = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    per = collections.defaultdict(lambda: [0, 0])
    sib = collections.Counter()
    ok = n = fail = 0
    for r in res:
        if r["verdict"] is None:
            fail += 1
            continue
        hit = r["verdict"] == r["expected"]
        ok += hit
        n += 1
        per[r["indicator_id"]][0] += hit
        per[r["indicator_id"]][1] += 1
        if r["expected"] and not r["verdict"] and r.get("better_sibling"):
            sib[(r["indicator_id"], r["better_sibling"])] += 1
    tp = sum(1 for r in res if r["expected"] and r["verdict"])
    fn = sum(1 for r in res if r["expected"] and r["verdict"] is False)
    tn = sum(1 for r in res if not r["expected"] and r["verdict"] is False)
    fp = sum(1 for r in res if not r["expected"] and r["verdict"])
    return {"name": path.stem, "acc": ok / n if n else 0, "n": n, "fail": fail, "per": dict(per),
            "tp": tp, "fn": fn, "tn": tn, "fp": fp, "sib": sib, "res": {r["pid"]: r for r in res}}


def _print_scores(paths):
    for p in paths:
        s = _score(p)
        print(f"\n{s['name']}: acc {s['acc']:.3f} ({s['n']} graded, {s['fail']} failed) "
              f"TP {s['tp']} FN {s['fn']} TN {s['tn']} FP {s['fp']}")
        print("  " + "  ".join(f"{i}:{s['per'].get(i, [0, 0])[0]}/{s['per'].get(i, [0, 0])[1]}" for i in NINE))
        if s["sib"]:
            print("  rejected-for-sibling: " + ", ".join(f"{a}→{b}×{c}" for (a, b), c in s["sib"].most_common()))


def cmd_report(a) -> int:
    paths = sorted(OUT.glob("grade_*.jsonl"))
    _print_scores(paths)
    if a.flips and len(paths) >= 2:
        base = _score(OUT / a.flips[0])
        other = _score(OUT / a.flips[1])
        for pid, r in other["res"].items():
            b = base["res"].get(pid)
            if b and b["verdict"] != r["verdict"]:
                print(f"FLIP {pid[:70]} exp={r['expected']} {b['verdict']}→{r['verdict']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diagnose")
    d.add_argument("--ledger", required=True)
    d.add_argument("--chars", type=int, default=900)
    b = sub.add_parser("build")
    b.add_argument("--ledger", required=True)
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--cap-pos", type=int, default=10)
    b.add_argument("--cap-neg", type=int, default=8)
    b.add_argument("--swap-per-indicator", type=int, default=6)
    g = sub.add_parser("grade")
    g.add_argument("--config", default="")
    g.add_argument("--rep", type=int, default=1)
    g.add_argument("--concurrency", type=int, default=16)
    g.add_argument("--budget", type=int, default=DEFAULT_BUDGET)
    r = sub.add_parser("report")
    r.add_argument("--flips", nargs=2, metavar=("BASE", "OTHER"))
    a = ap.parse_args()
    return {"diagnose": cmd_diagnose, "build": cmd_build, "grade": cmd_grade, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
