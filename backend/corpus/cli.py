"""Corpus CLI.

    python -m backend.corpus.cli catalogue --economy MY
    python -m backend.corpus.cli catalogue --economy MN --from-database   # eval corpus seed
    python -m backend.corpus.cli catalogue --economy SG --kinds Act SL
    python -m backend.corpus.cli build     --economy MY --limit 50
    python -m backend.corpus.cli resplit   --economy MY [--laws ID ...] [--dry-run]
    python -m backend.corpus.cli select    --economy MY [--pillar 6] [--k-mult 2] [--selector v1]
    python -m backend.corpus.cli stats
    python -m backend.corpus.cli refresh   --economy SG [--limit 3]    # check for new and changed laws
    python -m backend.corpus.cli refresh   --due                       # every one the schedule says
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="corpus", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("catalogue", help="enumerate an economy's in-force laws (L0)")
    c.add_argument("--economy", required=True)
    c.add_argument("--kinds", nargs="*", default=None,
                   help="SG: Act / SL. AU: Act / LegislativeInstrument.")
    c.add_argument("--max-items", type=int, default=None)
    c.add_argument("--no-codes", action="store_true", help="MY: skip the pdp.gov.my codes")
    c.add_argument("--from-database", action="store_true",
                   help="seed L0 from the panel's RDTII Database instead of a portal. "
                        "EVALUATION ONLY — the scored path never reads the corpus store, and "
                        "this is refused for an economy that has a real portal enumerator.")

    b = sub.add_parser("build", help="fetch + extract + split (L1-L3)")
    b.add_argument("--economy", required=True)
    b.add_argument("--limit", type=int, default=None)
    b.add_argument("--force", action="store_true")
    b.add_argument("--ocr", default=None)
    b.add_argument("--workers", type=int, default=None)

    r = sub.add_parser("resplit", help="split stored documents again from the extraction cache "
                                        "(L3 only: no fetch, no OCR)")
    r.add_argument("--economy", required=True)
    r.add_argument("--laws", nargs="*", default=None, help="law ids (default: all)")
    r.add_argument("--dry-run", action="store_true", help="report what would change")

    sel = sub.add_parser("select", help="L4: retrieval shortlist per indicator over the "
                                        "stored provisions (no LLM, no network)")
    sel.add_argument("--economy", required=True)
    sel.add_argument("--pillar", type=int, nargs="*", default=None,
                     help="pillars to select for (default 6 7); any of 1-12")
    sel.add_argument("--indicators", nargs="*", default=None, help="explicit indicator ids")
    sel.add_argument("--k", type=int, default=None, help="override the shortlist depth")
    sel.add_argument("--k-mult", type=float, default=1.0,
                     help="scale the shipped per-economy budget (reach experiments only)")
    sel.add_argument("--selector", choices=["v1", "v2"], default=None,
                     help="v2 (default) ranks one copy of a text stored several times; v1 ranks all")
    sel.add_argument("--no-store", action="store_true", help="compute, do not write L4 rows")

    s = sub.add_parser("stats", help="what is in the corpus store")
    s.add_argument("--economy", default=None)

    f = sub.add_parser("freshness", help="live-verify stored versions of an economy's laws")
    f.add_argument("--economy", required=True)
    f.add_argument("--limit", type=int, default=20)

    u = sub.add_parser("refresh", help="search and download again, keep what changed "
                                       "(no language model, no paid service)")
    which = u.add_mutually_exclusive_group(required=True)
    which.add_argument("--economy")
    which.add_argument("--due", action="store_true", help="all economies due by the saved schedule")
    u.add_argument("--limit", type=int, default=None, help="check the first N laws only")
    u.add_argument("--run-id", default=None, help=argparse.SUPPRESS)   # opened by the dashboard

    a = ap.parse_args(argv)
    from . import store
    store.init()

    if a.cmd == "catalogue":
        if a.from_database:
            from .catalogue_database import sweep_database
            print(json.dumps(sweep_database(a.economy), indent=1, ensure_ascii=False))
            return 0
        from .catalogue import sweep
        kw: dict = {}
        econ = a.economy.upper()
        if a.kinds:
            kw["kinds" if econ == "SG" else "collections"] = tuple(a.kinds)
        if a.max_items:
            kw["max_items"] = a.max_items
        if econ == "MY" and a.no_codes:
            kw["include_codes"] = False
        print(json.dumps(sweep(a.economy, **kw), indent=1))
    elif a.cmd == "build":
        from .build import build
        print(json.dumps(build(a.economy, limit=a.limit, force=a.force,
                               ocr_provider_name=a.ocr, extract_workers=a.workers), indent=1))
    elif a.cmd == "resplit":
        from .build import resplit
        print(json.dumps(resplit(a.economy, law_ids=a.laws, dry_run=a.dry_run,
                                 log=lambda m: print(m, file=sys.stderr)),
                         indent=1, ensure_ascii=False))
    elif a.cmd == "select":
        from . import select as sel_mod
        if a.indicators:
            ids = a.indicators
        else:
            ids = [i for p in (a.pillar or [6, 7]) for i in sel_mod.indicator_ids_for(p)]
        res = sel_mod.select_economy(a.economy, indicator_ids=ids, k=a.k, k_mult=a.k_mult,
                                     store_result=not a.no_store, selector=a.selector,
                                     log=lambda m: print(m, file=sys.stderr))
        cands = res.pop("candidates")
        res["n_candidates"] = {i: len(c) for i, c in cands.items()}
        res["aliases"] = len(res["aliases"])
        res["caches"] = sel_mod.cache_report()
        print(json.dumps(res, indent=1))
    elif a.cmd == "stats":
        print(json.dumps(store.stats(a.economy.upper() if a.economy else None), indent=1))
    elif a.cmd == "refresh":
        import psutil

        from ..console import enable_utf8_stdio
        from . import refresh as R
        enable_utf8_stdio()
        psutil.Process().nice(getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 15))
        code = 0
        for economy in (R.due() if a.due else [a.economy]):
            try:
                print(json.dumps(R.refresh(economy, trigger="schedule" if a.due else "manual",
                                           run_id=a.run_id, limit=a.limit), indent=1), flush=True)
            except Exception as e:  # noqa: BLE001 - recorded; the next economy still gets its turn
                print(f"[refresh] {economy}: {type(e).__name__}: {e}", flush=True)
                code = 1
        return code
    elif a.cmd == "freshness":
        from .version import check_freshness
        laws = store.list_laws(a.economy.upper())[: a.limit]
        res = check_freshness(a.economy, [law["law_id"] for law in laws])
        print(json.dumps({k: len(v) for k, v in res.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
