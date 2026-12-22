"""Do Indonesia's re-rank constants (`ranking:` in data/sources.yaml) hold out of sample?

    python tools/check_id_rerank.py --cache-dir <a measure_discovery.py cache with an ID run>

They were chosen on the same gold pairs they were scored on. This chooses them again with part
of the gold held out (one indicator, one law, or one pillar), scores each choice on the part it
never saw, and compares that with all-zero constants. A held-out INDICATOR still shares laws
with the others (one data-protection law answers several), which is why the held-out LAW row is
the stricter one.

Everything comes from the response cache; a URL missing from it would be asked of the portal by
`measure_discovery.py`'s wrapper, so run that tool for ID first. The search pool is fixed, so
only the ranking and the final cut are repeated per setting.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import measure_discovery as M  # noqa: E402
from backend.pipeline import adapter_indonesia as A  # noqa: E402
from backend.pipeline import discovery as D  # noqa: E402
from backend.pipeline import per_indicator as PI  # noqa: E402
from backend.rdtii import get_indicators  # noqa: E402

_CachedResponse = M._CachedResponse      # the cache was pickled by a `__main__` of that name
BUDGETS = (22, 40, 80)
NEUTRAL = (0, 0, 0, 0)
#: (position_bonus, issuer_free, issuer_decay, agreement_bonus)
GRID = [(pb, free, decay, agree)
        for pb in (0, .05, .1, .15, .2)
        for free, decay in ((0, 0), (3, .005), (3, .01), (3, .02), (5, .005), (5, .01),
                            (5, .02), (8, .01), (8, .02))
        for agree in (0, .01, .02)]


def pool(pillar: int, meter) -> dict:
    """The run's candidates as they stood BEFORE the re-rank, and the gold pairs each answers."""
    got = {}
    real = A._rerank
    A._rerank = lambda docs, cfg, pos=None: got.update(
        docs=[d.model_copy(deep=True) for d in docs], pos=dict(pos or {}))
    try:
        M.run_one("ID", pillar, True, None, {"id_bpk"}, meter, [], [])
    finally:
        A._rerank = real
    gold = M.gold_laws("benchmark", "dev", "ID", pillar)
    got["hits"] = {d.doc_id: {k for k, v in M.match("ID", gold, [d]).items() if v[1]}
                   for d in got["docs"]}
    got["pairs"] = {(i, law) for i, laws in gold.items() for law in laws}
    return got


def found(pools: dict, setting: tuple) -> dict[int, set]:
    """budget -> gold (indicator, law) pairs in the final shortlists of both pillars."""
    pb, free, decay, agree = setting
    cfg = {"position_bonus": pb, "position_span": 10, "issuer_free": free, "issuer_decay": decay,
           "agreement_bonus": agree, "agreement_cap": 0.08}
    out: dict[int, set] = {b: set() for b in BUDGETS}
    for pillar, p in pools.items():
        docs = [d.model_copy(deep=True) for d in p["docs"]]
        A._rerank(docs, cfg, p["pos"])
        docs = D._drop_unscoreable(D._dedup_by_law_title(docs, per_indicator=True),
                                   lambda *_: None, tally={})
        docs.sort(key=lambda d: d.relevance_score, reverse=True)
        order = [i.indicator_id for i in get_indicators(pillar)]
        for b in BUDGETS:
            for d in PI.cap_with_floor(docs, b, order):
                out[b] |= p["hits"][d.doc_id]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cache-dir", required=True)
    args = ap.parse_args()
    meter = M.Meter(Path(args.cache_dir))
    M.install(meter)
    pools = {p: pool(p, meter) for p in (6, 7)}
    results = {g: found(pools, g) for g in GRID}
    pairs = set().union(*(p["pairs"] for p in pools.values()))
    cfg = next(s for s in D.load_sources() if s.get("adapter") == "id_bpk")["ranking"]
    shipped = tuple(cfg[k] for k in ("position_bonus", "issuer_free", "issuer_decay",
                                     "agreement_bonus"))
    folds = {
        "one indicator": [{x for x in pairs if x[0] == i} for i in sorted({i for i, _ in pairs})],
        "one law": [{x for x in pairs if x[1] == n} for n in sorted({n for _, n in pairs})],
        "pillar 7 (chosen on 6)": [{x for x in pairs if x[0].startswith("P7")}],
        "pillar 6 (chosen on 7)": [{x for x in pairs if x[0].startswith("P6")}],
    }
    print(f"{len(pairs)} gold pairs; requests that left this machine: {dict(meter.network)}")
    for objective in ((22,), (40,), BUDGETS):
        def score(setting, keep) -> int:
            return sum(len(results[setting][b] & keep) for b in objective)

        def choose(train):
            # Ties go to the setting nearest neutral.
            return max(GRID, key=lambda g: (score(g, train), -g[0], -g[2], -g[3], g[1]))

        print(f"\nbudget(s) {objective}: in sample, shipped {score(shipped, pairs)}, "
              f"neutral {score(NEUTRAL, pairs)}")
        for name, parts in folds.items():
            picks = [choose(pairs - held) for held in parts]
            print(f"  held out {name}: chosen elsewhere "
                  f"{sum(score(g, h) for g, h in zip(picks, parts))}, neutral "
                  f"{sum(score(NEUTRAL, h) for h in parts)}; settings chosen {sorted(set(picks))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
