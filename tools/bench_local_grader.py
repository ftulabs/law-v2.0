#!/usr/bin/env python3
"""Benchmark the self-hosted grader (vLLM on `ml`) with the pipeline's REAL grading prompt.

Two measurements, both built from a past run's JSON traces under `outputs/` (no portal is
contacted, no paid API is called):

  throughput  — calls/s, p50/p95 latency, tokens, failures at several concurrency levels,
                each call a DIFFERENT provision so vLLM's prefix cache cannot flatter it.
  agreement   — re-grades a stratified sample of (provision, indicator) pairs whose verdict
                from the paid grader (deepseek-v4-flash) is recoverable from the trace, and
                compares.

What the trace can and cannot tell us about the paid grader (read before trusting `agreement`):
the JSON trace stores ONLY rows the grader ACCEPTED (auto_accepted / pending_review /
quarantined — quarantined rows were accepted by the grader and then refused by the second-pass
quote check or by confidence). Rejected verdicts are not persisted anywhere: not in the JSON,
not in SQLite (`outputs/veritrade.db` holds one old demo run), the grade cache was off, and the
batch logs name a rejection only by article number with no law. So the comparison set is:
  * POSITIVE  — grader-accepted rows (label "paid:accept");
  * NEG_PANEL — rows the paid grader REJECTED but a 2-model cross-check panel overturned
                (`Notes` says "Accepted by cross-model majority") — genuine paid rejections,
                borderline by construction;
  * NEG_PRESUMED — provisions from the same documents that the run did not map to ANY
                indicator and that carry none of the pillar 6/7 vocabulary (English concept
                terms, the indicators' native query terms, generic data words). These were
                most likely never shortlisted, so "paid would have rejected" is a PRESUMPTION.

HARD LIMITS (the host went down three times in an hour on 2026-09-25 under ~190 concurrent
requests): concurrency is capped at 16, a persistent ledger caps total requests (default 400,
counted across invocations in `<out>/ledger.jsonl`), and the first connection refusal/timeout
stops the whole run — no retries.

    python tools/bench_local_grader.py probe
    python tools/bench_local_grader.py throughput --levels 1,4,8,16 --calls 8,16,32,48
    python tools/bench_local_grader.py agreement --n 150
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import re
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.config import settings                                    # noqa: E402
from backend.pipeline import extraction, mapping                       # noqa: E402
from backend.pipeline.confidence import _PILLAR_CONCEPT_TERMS          # noqa: E402
from backend.pipeline.ocr import _content_key, EXTRACT_FORMAT_VERSION  # noqa: E402
from backend.providers.llm_base import LLMProvider                     # noqa: E402
from backend.rdtii import get_indicators                               # noqa: E402
from backend.rdtii.query_terms_i18n import native_terms                # noqa: E402
from backend.schemas import DiscoveredDoc, OCRMetrics, Provision       # noqa: E402

MAX_CONCURRENCY = 16
DEFAULT_BUDGET = 400
RUN_DIR = ROOT / "outputs" / "rt_0930"
OUT_DIR = ROOT / "logs" / "grader_bench_ml"
GENERIC_DATA_WORDS = (
    "data", "information", "record", "privacy", "cyber", "computer", "electronic", "network",
    "数据", "信息", "网络", "记录", "个人", "电子",
    "ข้อมูล", "สารสนเทศ", "คอมพิวเตอร์", "ไซเบอร์", "บันทึก", "อิเล็กทรอนิกส์",
    "данн", "информац", "сет", "электрон",
)
PLACEHOLDER_LAWS = {"No provision found", "Not assessed"}
OVERTURN_MARK = "Accepted by cross-model majority"
INDICATORS = {i.indicator_id: i for p in (6, 7) for i in get_indicators(p)}


# ───────────────────────── guarded client ─────────────────────────
class Guard:
    """Budget + concurrency + stop-on-refusal, shared by every request this process sends."""

    def __init__(self, out: Path, budget: int):
        self.ledger = out / "ledger.jsonl"
        out.mkdir(parents=True, exist_ok=True)
        self.used = sum(1 for _ in self.ledger.open(encoding="utf-8")) if self.ledger.exists() else 0
        self.budget = budget
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.stop_reason = ""

    def take(self, tag: str) -> bool:
        with self.lock:
            if self.stop.is_set() or self.used >= self.budget:
                return False
            self.used += 1
            with self.ledger.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "tag": tag}) + "\n")
            return True

    def halt(self, why: str) -> None:
        with self.lock:
            if not self.stop.is_set():
                self.stop_reason = why
                self.stop.set()
                print(f"[STOP] {why}", flush=True)


def make_client():
    from openai import OpenAI
    import httpx
    return OpenAI(base_url=settings.local_llm_base_url.split(",")[0].strip(),
                  api_key=settings.local_llm_api_key or "not-needed",
                  max_retries=0, timeout=httpx.Timeout(600.0, connect=5.0))


def grade_call(client, guard: Guard, system: str, user: str, tag: str) -> dict:
    """One grading call, sent EXACTLY as `LocalLLM.complete_json` sends it (same suffix,
    temperature 0, no max_tokens), but keeping the raw response for measurement."""
    import openai
    if not guard.take(tag):
        return {"skipped": True}
    sys_msg = system + "\nReturn ONLY a valid JSON object, no prose, no code fences."
    t0 = time.perf_counter()
    try:
        resp = client.chat.completions.create(
            model=settings.local_llm_model, temperature=0,
            messages=[{"role": "system", "content": sys_msg},
                      {"role": "user", "content": user}])
    except (openai.APIConnectionError, openai.APITimeoutError) as e:
        guard.halt(f"{type(e).__name__}: {e}")
        return {"error": f"{type(e).__name__}: {e}"[:200], "latency": time.perf_counter() - t0}
    except Exception as e:                                              # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"[:200], "latency": time.perf_counter() - t0}
    dt = time.perf_counter() - t0
    ch = resp.choices[0]
    content = ch.message.content or ""
    reasoning = (getattr(ch.message, "reasoning_content", None)
                 or getattr(ch.message, "reasoning", None)
                 or (ch.message.model_extra or {}).get("reasoning_content")
                 or (ch.message.model_extra or {}).get("reasoning") or "")
    u = resp.usage
    details = getattr(u, "completion_tokens_details", None)
    parsed = LLMProvider._parse_json(content or "{}")
    return {
        "latency": dt, "finish_reason": ch.finish_reason,
        "prompt_tokens": u.prompt_tokens if u else None,
        "completion_tokens": u.completion_tokens if u else None,
        "reasoning_tokens": getattr(details, "reasoning_tokens", None) if details else None,
        "reasoning_chars": len(reasoning), "think_tag_in_content": "<think>" in content or "</think>" in content,
        "content_chars": len(content), "parse_ok": bool(parsed) and not parsed.get("_parse_error"),
        "graded": parsed,
    }


# ───────────────────────── data from the traces ─────────────────────────
def load_run(econ: str) -> dict:
    f = sorted(RUN_DIR.glob(f"{econ}_P67_*.json"))[-1]
    return json.loads(f.read_text(encoding="utf-8"))


def prov_from_mapping(m: dict) -> Provision:
    return Provision(provision_id=m["provision_id"], doc_id=m["provision_id"].split("#")[0],
                     economy=m["economy"], law_name=m["law_name"], law_number=m.get("law_number"),
                     article_section=m["article_section"], verbatim_snippet=m["verbatim_snippet"],
                     source_url=m["source_url"], location_ref=m.get("location_reference"))


def doc_provisions(run: dict) -> list[Provision]:
    """Re-split each of the run's documents from the LOCAL extraction cache only (never fetch)."""
    out: list[Provision] = []
    for d in run["run"]["documents"]:
        try:
            doc = DiscoveredDoc.model_validate({k: v for k, v in d.items() if k != "raw_text"})
        except Exception:                                               # noqa: BLE001
            continue
        key = _content_key(doc)
        if not key:
            continue
        hits = sorted((settings.cache_path / "_extracted").glob(f"{key}_*_{EXTRACT_FORMAT_VERSION}.json"))
        if not hits:
            continue
        data = json.loads(hits[0].read_text(encoding="utf-8"))
        try:
            out += extraction.extract_provisions(doc, data["text"],
                                                 OCRMetrics.model_validate(data["metrics"]))
        except Exception:                                               # noqa: BLE001
            continue
    return out


def _vocab(econ: str) -> list[str]:
    words = [w for p in (6, 7) for w in _PILLAR_CONCEPT_TERMS.get(p, ())]
    for iid in INDICATORS:
        words += [t.lower() for t in INDICATORS[iid].query_terms]
        words += [t.lower() for t in native_terms(iid, econ)]
    return [w for w in set(words + list(GENERIC_DATA_WORDS)) if len(w) >= 2]


def clearly_unrelated(p: Provision, vocab: list[str]) -> bool:
    low = p.verbatim_snippet.lower()
    return 200 <= len(low) <= 4000 and not any(w in low for w in vocab)


def build_agreement_set(economies: list[str], n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    pos, neg_panel, neg_presumed = [], [], []
    for econ in economies:
        run = load_run(econ)
        maps = [m for m in run["mappings"] if m["law_name"] not in PLACEHOLDER_LAWS
                and m["indicator_id"] in INDICATORS and m.get("provision_id")]
        mapped_ids = {m["provision_id"] for m in maps}
        for m in maps:
            item = {"economy": econ, "indicator_id": m["indicator_id"],
                    "provision": prov_from_mapping(m).model_dump(mode="json"),
                    "paid_status": m["review_status"], "paid_rationale": m["mapping_rationale"]}
            if OVERTURN_MARK in (m.get("notes") or ""):
                neg_panel.append({**item, "group": "NEG_PANEL", "paid": False})
            else:
                pos.append({**item, "group": "POSITIVE", "paid": True})
        vocab = _vocab(econ)
        cands = [p for p in doc_provisions(run)
                 if p.provision_id not in mapped_ids and clearly_unrelated(p, vocab)]
        rng.shuffle(cands)
        for p in cands[:40]:
            neg_presumed.append({"economy": econ, "provision": p.model_dump(mode="json"),
                                 "group": "NEG_PRESUMED", "paid": False, "paid_status": None,
                                 "paid_rationale": "(no verdict stored — presumed rejection)"})
    # Stratify: indicator x economy round-robin for positives, ~60% of the set.
    n_pos, n_panel = round(n * 0.6), round(n * 0.13)
    n_neg = n - n_pos - min(n_panel, len(neg_panel))
    by = collections.defaultdict(list)
    for it in pos:
        by[(it["indicator_id"], it["economy"])].append(it)
    for v in by.values():
        rng.shuffle(v)
    chosen, keys = [], sorted(by)
    while len(chosen) < n_pos and any(by[k] for k in keys):
        for k in keys:
            if by[k] and len(chosen) < n_pos:
                chosen.append(by[k].pop())
    rng.shuffle(neg_panel)
    chosen += neg_panel[:n_panel]
    # Presumed negatives: give each an indicator, cycling all nine so every indicator has some.
    per_econ = collections.defaultdict(list)
    for it in neg_presumed:
        per_econ[it["economy"]].append(it)
    ids, i, picked = sorted(INDICATORS), 0, []
    while len(picked) < n_neg and any(per_econ.values()):
        for e in economies:
            if per_econ[e] and len(picked) < n_neg:
                it = per_econ[e].pop()
                picked.append({**it, "indicator_id": ids[i % len(ids)]})
                i += 1
    return chosen + picked


def throughput_set(economies: list[str], k: int, seed: int, exclude: set) -> list[dict]:
    """Distinct, realistic shortlist items: topical provisions not in the agreement set."""
    rng = random.Random(seed + 1)
    pool = []
    for econ in economies:
        run = load_run(econ)
        for m in run["mappings"]:
            if (m["law_name"] in PLACEHOLDER_LAWS or m["indicator_id"] not in INDICATORS
                    or not m.get("provision_id")):
                continue
            key = (m["provision_id"], m["indicator_id"])
            if key in exclude:
                continue
            # pair the provision with a DIFFERENT indicator than it was accepted for: a
            # realistic shortlist call (mostly rejections, like a real run) and a new prompt
            other = rng.choice([i for i in INDICATORS if i != m["indicator_id"]])
            pool.append({"economy": econ, "indicator_id": other,
                         "provision": prov_from_mapping(m).model_dump(mode="json")})
    rng.shuffle(pool)
    seen, out = set(), []
    for it in pool:
        sig = (it["provision"]["provision_id"], it["indicator_id"])
        if sig not in seen:
            seen.add(sig)
            out.append(it)
        if len(out) >= k:
            break
    return out


def prompt_for(it: dict) -> str:
    return mapping._user_prompt(INDICATORS[it["indicator_id"]], Provision.model_validate(it["provision"]))


# ───────────────────────── runners ─────────────────────────
def run_batch(items, conc, guard, tag):
    client = make_client()
    conc = min(conc, MAX_CONCURRENCY)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=conc) as ex:
        res = list(ex.map(lambda it: grade_call(client, guard, mapping.SYSTEM, prompt_for(it), tag), items))
    return res, time.perf_counter() - t0


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))] if xs else None


def summarise(res, wall):
    ok = [r for r in res if "latency" in r and "error" not in r]
    lat = [r["latency"] for r in ok]
    return {
        "sent": sum(1 for r in res if not r.get("skipped")), "ok": len(ok),
        "failed": sum(1 for r in res if "error" in r), "skipped": sum(1 for r in res if r.get("skipped")),
        "wall_s": round(wall, 1), "calls_per_s": round(len(ok) / wall, 3) if wall else None,
        "p50_s": round(statistics.median(lat), 2) if lat else None,
        "p95_s": round(pct(lat, 0.95), 2) if lat else None,
        "prompt_tok_mean": round(statistics.mean(r["prompt_tokens"] for r in ok)) if ok else None,
        "completion_tok_mean": round(statistics.mean(r["completion_tokens"] for r in ok)) if ok else None,
        "completion_tok_max": max((r["completion_tokens"] for r in ok), default=None),
        "reasoning_tok_reported": sorted({r["reasoning_tokens"] for r in ok} - {None})[:5],
        "reasoning_chars_max": max((r["reasoning_chars"] for r in ok), default=0),
        "think_tag_in_content": sum(r["think_tag_in_content"] for r in ok),
        "finish_reasons": dict(collections.Counter(r["finish_reason"] for r in ok)),
        "json_parse_ok": sum(r["parse_ok"] for r in ok),
        "errors": [r["error"] for r in res if "error" in r][:5],
    }


def cmd_probe(a, guard):
    it = throughput_set(a.economies, 1, a.seed + 99, set())[0]
    r = grade_call(make_client(), guard, mapping.SYSTEM, prompt_for(it), "probe")
    print(json.dumps({k: v for k, v in r.items()}, ensure_ascii=False, indent=1)[:3000])


def cmd_throughput(a, guard):
    levels = [int(x) for x in a.levels.split(",")]
    calls = [int(x) for x in a.calls.split(",")]
    agree_keys = {(i["provision"]["provision_id"], i["indicator_id"])
                  for i in build_agreement_set(a.economies, a.n, a.seed)}
    total = sum(calls)
    items = throughput_set(a.economies, total, a.seed, agree_keys)
    out, k = [], 0
    for lvl, n in zip(levels, calls):
        if guard.stop.is_set():
            break
        batch, k = items[k:k + n], k + n
        res, wall = run_batch(batch, lvl, guard, f"tp{lvl}")
        s = {"concurrency": min(lvl, MAX_CONCURRENCY), **summarise(res, wall)}
        print(json.dumps(s), flush=True)
        out.append(s)
        time.sleep(3)
    (a.out / "throughput.json").write_text(json.dumps(
        {"model": settings.local_llm_model, "base_url": settings.local_llm_base_url,
         "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"), "levels": out,
         "stopped": guard.stop_reason}, indent=1), encoding="utf-8")


def kappa(a, b):
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return (po - pe) / (1 - pe) if pe < 1 else float("nan")


def cmd_agreement(a, guard):
    items = build_agreement_set(a.economies, a.n, a.seed)
    print(f"agreement set: {len(items)} pairs "
          f"{dict(collections.Counter(i['group'] for i in items))}", flush=True)
    res, wall = run_batch(items, a.concurrency, guard, "agree")
    rows = []
    for it, r in zip(items, res):
        g = r.get("graded") or {}
        ok = "error" not in r and not r.get("skipped") and r.get("parse_ok")
        rows.append({**{k: v for k, v in it.items() if k != "provision"},
                     "provision_id": it["provision"]["provision_id"],
                     "law": it["provision"]["law_name"], "article": it["provision"]["article_section"],
                     "snippet": it["provision"]["verbatim_snippet"][:300],
                     "local_ok": bool(ok), "local": mapping._relevant(g) if ok else None,
                     "local_rationale": g.get("rationale"), "local_better_sibling": g.get("better_sibling"),
                     "local_legal_match": g.get("legal_match"), "latency": r.get("latency"),
                     "completion_tokens": r.get("completion_tokens"), "error": r.get("error")})
    with (a.out / "agreement_rows.jsonl").open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    done = [r for r in rows if r["local_ok"]]
    paid, loc = [r["paid"] for r in done], [r["local"] for r in done]
    conf = collections.Counter((p, l) for p, l in zip(paid, loc))
    per_ind = {}
    for iid in sorted(INDICATORS):
        sub = [r for r in done if r["indicator_id"] == iid]
        per_ind[iid] = {"n": len(sub), "agree": sum(r["paid"] == r["local"] for r in sub),
                        "paid_yes": sum(r["paid"] for r in sub),
                        "local_yes_on_paid_yes": sum(r["local"] for r in sub if r["paid"]),
                        "local_yes_on_paid_no": sum(r["local"] for r in sub if not r["paid"])}
    per_group = {}
    for grp in ("POSITIVE", "NEG_PANEL", "NEG_PRESUMED"):
        sub = [r for r in done if r["group"] == grp]
        per_group[grp] = {"n": len(sub), "local_accept": sum(r["local"] for r in sub)}
    pos_by_status = collections.defaultdict(lambda: [0, 0])
    for r in done:
        if r["group"] == "POSITIVE":
            pos_by_status[r["paid_status"]][0] += 1
            pos_by_status[r["paid_status"]][1] += r["local"]
    per_econ = {}
    for e in a.economies:
        sub = [r for r in done if r["economy"] == e]
        per_econ[e] = {"n": len(sub), "agree": sum(r["paid"] == r["local"] for r in sub)}
    summary = {
        "model": settings.local_llm_model, "pairs": len(items), "graded_ok": len(done),
        "failed_or_unparsed": len(items) - len(done), "wall_s": round(wall, 1),
        "agreement": round(sum(p == l for p, l in zip(paid, loc)) / len(done), 3) if done else None,
        "cohen_kappa": round(kappa(paid, loc), 3) if done else None,
        "confusion": {"paid_yes_local_yes": conf[(True, True)], "paid_yes_local_no": conf[(True, False)],
                      "paid_no_local_yes": conf[(False, True)], "paid_no_local_no": conf[(False, False)]},
        "per_group": per_group, "positives_by_paid_status": {k: {"n": v[0], "local_accept": v[1]}
                                                              for k, v in pos_by_status.items()},
        "per_indicator": per_ind, "per_economy": per_econ, "stopped": guard.stop_reason,
    }
    (a.out / "agreement_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["probe", "throughput", "agreement"])
    ap.add_argument("--economies", default="SG,MY,CN,TH")
    ap.add_argument("--levels", default="1,4,8,16")
    ap.add_argument("--calls", default="8,16,32,48")
    ap.add_argument("--n", type=int, default=150)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--budget", type=int, default=DEFAULT_BUDGET)
    ap.add_argument("--seed", type=int, default=20261219)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    ap.add_argument("--dry-run", action="store_true", help="build the sets, send nothing")
    a = ap.parse_args()
    a.economies = [e.strip().upper() for e in a.economies.split(",") if e.strip()]
    if any(int(x) > MAX_CONCURRENCY for x in a.levels.split(",")) or a.concurrency > MAX_CONCURRENCY:
        ap.error(f"concurrency is capped at {MAX_CONCURRENCY}")
    guard = Guard(a.out, a.budget)
    print(f"[bench] model={settings.local_llm_model} url={settings.local_llm_base_url} "
          f"ledger {guard.used}/{guard.budget} requests used", flush=True)
    if a.dry_run:
        items = build_agreement_set(a.economies, a.n, a.seed)
        print(collections.Counter((i["group"], i["economy"]) for i in items))
        print(collections.Counter(i["indicator_id"] for i in items))
        return
    {"probe": cmd_probe, "throughput": cmd_throughput, "agreement": cmd_agreement}[a.cmd](a, guard)


if __name__ == "__main__":
    main()
