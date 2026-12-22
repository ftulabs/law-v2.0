"""Discovery-only measurement: what `discover_live` finds, per indicator, against the gold laws.

    python tools/measure_discovery.py --economies CN ID RU IN --pillars 6 7 \
        --budgets 22 40 80 --switch off on --out logs/measure_discovery

No extraction, no grading, no LLM. For each (economy, pillar, switch, budget) it runs
`discovery.discover_live` on the search-driven portal lanes and reports:

  docs        documents kept (laws, on a section-unit portal such as India Code)
  gold        distinct gold laws (benchmark dev split by default) whose law is among them
  per ind.    the same per indicator, plus how many kept documents each indicator's terms found
  requests    LOGICAL requests the run made (portal pages, browser fetches, API calls — counted
              whether or not this process had already fetched the URL) and NETWORK requests
              (the ones that actually left this machine)
  wall        seconds

POLITENESS. Search results do not depend on the budget, so every response is kept in memory
for the whole process: the three budgets of one (economy, pillar, switch) cost the network one
run, and a later run asks the portal only for what it has not been asked before. The fetch
layer's own delays and robots.txt checks are untouched (they run inside `portal_get` /
`scrapling_fetch`, which this wraps, not replaces). An economy whose portal throttles or
refuses (`--stop-after-failures` consecutive failed requests) is stopped and reported.

WHAT IS LEFT OUT, AND WHY. Only the lanes the per-indicator work changes are run (`--lanes`,
default cn_portal id_bpk ru_ips in_dspace). The web-search lanes are skipped (every engine
answers 403; each would spend minutes establishing it), and `cn_gazette` is skipped (it is
query-independent, and a cold cache screens ~6,000 gazette texts at 1 request/s). Russia's lane
fetches each kept law's BODY as part of discovery; for this measurement the body fetch and the
current-redaction lookup are stubbed (a row is kept as if its body arrived), since neither
changes which law a row is.

ADDED 2026-12-19. `--budgets default` measures the DEPLOYED budget (no explicit `max_docs`, so
each lane's `adds_docs:` applies — pass `--lanes cn_portal cn_gazette` to measure China as
shipped; the gazette lane reads its own warm screen cache and asks www.gov.cn only for the
index and the newest issues). `--cache-dir` persists every response so a re-measurement after a
code change asks a portal only for URLs it has not answered before (logical requests are still
counted as a deployed run would make them). `candidates.csv` lists every row a lane returned,
with its rank, score, instrument status, whether it was kept and which gold law it is.

LAW IDENTITY. Imported, read-only, from `tools/stage_ledger.py` (`gold_key`, `same_law`,
`_ident`). Because the benchmark names ID/RU/IN laws in English while the portals title them in
Indonesian/Russian/India Code style, a SUPPLEMENTARY match is also reported (`gold+`): the
instrument class + number (+ year) read from both sides (UU 27/2022 = "Law No.27 … 2022"; Указ
№ 646 = "Decree … No. 646"), and a name key with "No. N" and punctuation removed (India Code's
"The Digital Personal Data Protection Act, 2023" = "Digital Personal Data Protection Act No. 22
2023"). `gold` is the ledger's rule alone.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from backend.config import settings  # noqa: E402
from backend.eval.gold_items import load_gold_items  # noqa: E402
from backend.schemas import Economy  # noqa: E402
from stage_ledger import _ident, gold_key, same_law  # noqa: E402

DEFAULT_LANES = ("cn_portal", "id_bpk", "ru_ips", "in_dspace")
#: The shipped budget, read before any run overrides it (`--budgets default`).
DEFAULT_MAX_DOCS = settings.discovery_max_docs
RU_ROWS: list[dict] = []


# ─────────────────────────── request accounting + in-process cache ───────────────────────────
class _CachedResponse:
    """What the lanes read off an httpx response, frozen so it can sit in the disk cache."""

    def __init__(self, r) -> None:
        self.url = str(getattr(r, "url", ""))
        self.status_code = int(getattr(r, "status_code", 200))
        self.content = bytes(getattr(r, "content", b"") or b"")
        self.text = getattr(r, "text", "") or ""
        self.encoding = getattr(r, "encoding", None)
        self.headers = dict(getattr(r, "headers", {}) or {})


class Meter:
    def __init__(self, cache_dir: Path | None = None) -> None:
        self.logical = 0
        self.logical_by_host = Counter()    # host -> requests a deployed run would make
        self.network = Counter()            # host -> requests that left the machine
        self.failures_in_a_row = 0
        self.cache: dict = {}
        self.cache_dir = cache_dir
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def host(self, url: str) -> str:
        m = re.match(r"https?://([^/]+)", url or "")
        return m.group(1) if m else "?"

    # Disk cache (opt-in, `--cache-dir`): search results do not depend on the budget or the
    # switch, so a re-measurement after a code change asks the portal only for URLs it has not
    # been asked before. Keyed by the full request identity; never read by the pipeline itself.
    def _path(self, key) -> Path | None:
        if not self.cache_dir:
            return None
        import hashlib
        return self.cache_dir / (hashlib.sha1(repr(key).encode("utf-8")).hexdigest() + ".pkl")

    def lookup(self, key):
        if key in self.cache:
            return True, self.cache[key]
        p = self._path(key)
        if p is not None and p.exists():
            import pickle
            try:
                self.cache[key] = pickle.loads(p.read_bytes())
                return True, self.cache[key]
            except Exception:                         # noqa: BLE001 — a bad entry is a miss
                pass
        return False, None

    def store(self, key, value) -> None:
        self.cache[key] = value
        p = self._path(key)
        if p is not None:
            import pickle
            try:
                p.write_bytes(pickle.dumps(value))
            except Exception:                         # noqa: BLE001
                pass


def install(meter: Meter) -> None:
    """Wrap the three request paths the lanes use. Idempotent per process."""
    from backend.pipeline import adapter_india, adapter_russia, portal, scrapling_fetch

    real_get = portal.portal_get
    real_fetch = scrapling_fetch.fetch
    real_india = adapter_india._get

    def portal_get(client, url, log, tries=4, memo=False, **kw):
        meter.logical += 1
        meter.logical_by_host[meter.host(url)] += 1
        key = ("get", url, tuple(sorted(kw.items())) if kw else ())
        hit, val = meter.lookup(key)
        if hit:
            return val
        meter.network[meter.host(url)] += 1
        r = real_get(client, url, log, tries=tries, memo=memo, **kw)
        meter.failures_in_a_row = 0 if r is not None else meter.failures_in_a_row + 1
        if r is not None:
            r = _CachedResponse(r)
            meter.store(key, r)
        return r

    def fetch(url, *a, **kw):
        meter.logical += 1
        meter.logical_by_host[meter.host(url)] += 1
        key = ("fetch", url)
        hit, val = meter.lookup(key)
        if hit:
            return val
        meter.network[meter.host(url)] += 1
        r = real_fetch(url, *a, **kw)
        meter.failures_in_a_row = 0 if r is not None else meter.failures_in_a_row + 1
        if r is not None:
            meter.store(key, r)
        return r

    def india_get(client, path, **params):
        meter.logical += 1
        meter.logical_by_host["indiacode.gov.in"] += 1
        key = ("india", path, tuple(sorted(params.items())))
        hit, val = meter.lookup(key)
        if hit:
            return val
        meter.network["indiacode.gov.in"] += 1
        try:
            r = real_india(client, path, **params)
        except Exception:
            meter.failures_in_a_row += 1
            raise
        meter.failures_in_a_row = 0
        meter.store(key, r)
        return r

    portal.portal_get = portal_get
    scrapling_fetch.fetch = fetch
    adapter_india._get = india_get

    # India Code's file lookup (two API calls per Rule/Regulation kept) goes through the raw
    # client, so it bypassed both the count and the cache until 2026-12-22.
    from backend.pipeline import adapter_regulator_listing
    real_pdf = adapter_regulator_listing._bitstream_pdf

    def bitstream_pdf(client, item):
        meter.logical += 2
        meter.logical_by_host["indiacode.gov.in"] += 2
        key = ("india_pdf", item.get("uuid") or item.get("id") or item.get("handle"))
        hit, val = meter.lookup(key)
        if hit:
            return val
        meter.network["indiacode.gov.in"] += 2
        val = real_pdf(client, item)
        if val:
            meter.store(key, val)
        return val

    adapter_regulator_listing._bitstream_pdf = bitstream_pdf

    # Thailand POSTs its searches on the raw client (its article fetches have their own disk
    # cache and are not counted here).
    from backend.pipeline import adapter_thailand
    real_th = adapter_thailand._search

    def th_search(client, api_base, headers, term, search_type, log):
        meter.logical += 1
        meter.logical_by_host[meter.host(api_base)] += 1
        key = ("th_search", term, search_type)
        hit, val = meter.lookup(key)
        if hit:
            return val
        meter.network[meter.host(api_base)] += 1
        val = real_th(client, api_base, headers, term, search_type, log)
        if val is not None:
            meter.store(key, val)
        return val

    adapter_thailand._search = th_search
    # Russia ranks every candidate row with `_relevance` and fetches only the top of the list,
    # so the adapter never RETURNS its pre-cut candidates; record them as they are ranked.
    real_rel = adapter_russia._relevance

    def relevance(row, indicators):
        RU_ROWS.append(dict(row))
        return real_rel(row, indicators)

    adapter_russia._relevance = relevance
    # Russia: discovery-only — keep the row as if its body arrived (see module docstring).
    adapter_russia._seed_body = lambda client, url, log: True
    adapter_russia._current_body_url = lambda client, row, log: adapter_russia.body_url(row["nd"])


# ─────────────────────────── gold ───────────────────────────
_ID_CLASS = (("bank indonesia", "pbi"), ("financial servic", "pojk"), ("otoritas jasa", "pojk"),
             ("presidential", "perpres"), ("minister", "permen"), ("government", "pp"),
             ("law no", "uu"), ("omnibus", "uu"))
_ID_DOC_CLASS = (("undang-undang", "uu"), ("peraturan pemerintah", "pp"),
                 ("peraturan presiden", "perpres"), ("peraturan menteri", "permen"),
                 ("peraturan bank indonesia", "pbi"), ("ojk", "pojk"),
                 ("otoritas jasa keuangan", "pojk"))
_RU_CLASS = (("decree of the president", "ukaz"), ("federal law", "fz"))
_RU_DOC_CLASS = (("указ президента", "ukaz"), ("федеральный закон", "fz"))


def _first(pairs, text: str) -> str | None:
    low = (text or "").lower()
    return next((c for needle, c in pairs if needle in low), None)


def _name_core(name: str) -> str:
    t = (name or "").lower()
    t = re.sub(r"《[^》]*》", " ", t)
    t = re.sub(r"\bno\.?\s*\d+\b", " ", t)
    t = re.sub(r"^\s*the\s+", " ", t)
    t = re.sub(r"[^\w\s]", " ", t)
    return " ".join(t.split())


def supp_gold_key(economy: str, names: list[str]) -> dict:
    name = names[0] if names else ""
    out = {"core": _name_core(name) if economy == "IN" else ""}
    if economy == "ID":
        m = re.search(r"no\.?\s*(\d+)", name, re.I)
        years = re.findall(r"\b((?:19|20)\d{2})\b", name)
        out["id"] = (_first(_ID_CLASS, name), m.group(1) if m else None,
                     years[-1] if years else None)
    if economy == "RU":
        m = re.search(r"no\.?\s*(\d+)", name, re.I)
        out["ru"] = (_first(_RU_CLASS, name), m.group(1) if m else None)
    return out


def supp_same(economy: str, k: dict, doc) -> bool:
    text = " ".join(x for x in (doc.law_name, doc.title, doc.law_number) if x)
    if economy == "IN" and k.get("core") and len(k["core"]) >= 12:
        d = _name_core(doc.law_name or doc.title)
        if d and (k["core"] == d or k["core"] in d or d in k["core"]) and len(d) >= 12:
            return True
    if economy == "ID" and k.get("id") and all(k["id"]):
        cls, num, year = k["id"]
        m = re.search(r"nomor\s+(\d+)\s+tahun\s+((?:19|20)\d{2})", text, re.I)
        return bool(m and m.group(1) == num and m.group(2) == year
                    and _first(_ID_DOC_CLASS, text) == cls)
    if economy == "RU" and k.get("ru") and all(k["ru"]):
        cls, num = k["ru"]
        m = re.search(r"№\s*(\d+)(?!\s*-)", text)
        return bool(m and m.group(1) == num and _first(_RU_DOC_CLASS, text) == cls)
    return False


def gold_laws(source: str, split: str | None, economy: str, pillar: int) -> dict:
    """indicator -> {law label: (ledger key, supplementary key)} — distinct laws per indicator."""
    items = load_gold_items(source, splits=[split] if (split and source == "benchmark") else None,
                            economies=[economy], pillars=[pillar])
    out: dict[str, dict] = defaultdict(dict)
    for it in items:
        label = (it.law_names[0] if it.law_names else "").strip()
        if not label or label in out[it.indicator_id]:
            continue
        out[it.indicator_id][label] = (gold_key(it), supp_gold_key(economy, it.law_names))
    return out


def match(economy: str, gold: dict, docs) -> dict:
    idents = [(_ident([d.law_name, d.title], [d.law_number or ""], [d.source_url]), d)
              for d in docs]
    res = {}
    for ind, laws in gold.items():
        for label, (k, sk) in laws.items():
            led = any(same_law(k, i) for i, _ in idents)
            sup = led or any(supp_same(economy, sk, d) for _, d in idents)
            res[(ind, label)] = (led, sup)
    return res


# ─────────────────────────── one run ───────────────────────────
def run_one(economy: str, pillar: int, switch: bool, budget: int | None, lanes: set[str],
            meter: Meter, log_lines: list[str], candidates: list) -> list:
    """One discover_live run. `candidates` receives every document a lane RETURNED, before
    any cut — so a gold law that was found and then cut is told apart from one never found.

    `budget=None` is the DEPLOYED budget: `settings.discovery_max_docs` at its shipped value and
    no explicit `max_docs`, so every lane's `adds_docs:` slots apply (China's gazette lane)."""
    from backend.pipeline import discovery, portal
    real_load = discovery.load_sources
    settings.discovery_per_indicator = switch
    # Russia's and Thailand's statute adapters read the setting itself (they fetch bodies up to
    # it), so for them an explicit budget sets it. Everywhere else it stays at the shipped
    # value: it is the BASE share an explicit total is divided by
    # (`per_indicator.split_budget`), so overriding it would measure a split nobody deploys.
    settings.discovery_max_docs = (
        budget if budget and lanes & {"ru_ips", "th_law_api"} else DEFAULT_MAX_DOCS)
    discovery.load_sources = lambda: [s for s in real_load() if s.get("adapter") in lanes]
    wrapped = {}

    def _wrap(fn):
        def inner(*a, **kw):
            got = fn(*a, **kw)
            candidates.extend(got)
            return got
        return inner

    for name in lanes:
        if name in discovery._ADAPTERS:
            wrapped[("d", name)] = discovery._ADAPTERS[name]
            discovery._ADAPTERS[name] = _wrap(discovery._ADAPTERS[name])
    import backend.pipeline.adapter_china  # noqa: F401 — make sure registrations ran
    import backend.pipeline.adapter_cn_gazette  # noqa: F401
    import backend.pipeline.adapter_indonesia  # noqa: F401
    import backend.pipeline.adapter_russia  # noqa: F401
    for name in lanes:
        fn = portal.get_adapter(name)
        if fn is not None:
            wrapped[("p", name)] = (fn, portal.enumerates_portal(name))
            portal.register(name, _wrap(fn), enumerates_portal=portal.enumerates_portal(name))
    RU_ROWS.clear()
    try:
        return discovery.discover_live(Economy(economy), pillar=pillar, max_docs=budget or None,
                                       log=log_lines.append)
    finally:
        if RU_ROWS:
            from backend.pipeline import adapter_russia
            seen = {d.law_number for d in candidates if d.law_number}
            for r in RU_ROWS:
                if r.get("designation") in seen:
                    continue
                seen.add(r.get("designation"))
                candidates.append(portal.make_doc(
                    Economy(economy), adapter_russia.body_url(r["nd"]),
                    r.get("subject") or r.get("designation") or "", "ru_ips",
                    law_number=r.get("designation") or None))
        discovery.load_sources = real_load
        for (kind, name), v in wrapped.items():
            if kind == "d":
                discovery._ADAPTERS[name] = v
            else:
                portal.register(name, v[0], enumerates_portal=v[1])


def _default_budget(economy: str, lanes: set[str]) -> int:
    """What `discover_live` spends with no explicit `max_docs` on these lanes."""
    from backend.pipeline import discovery
    return DEFAULT_MAX_DOCS + sum(int(s.get("adds_docs") or 0) for s in discovery.load_sources()
                                  if s.get("economy") == economy and s.get("adapter") in lanes)


def law_units(docs) -> int:
    from backend.pipeline.discovery import _budget_key
    return len({_budget_key(d) for d in docs})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--economies", nargs="+", default=["CN", "ID", "RU", "IN"])
    ap.add_argument("--pillars", nargs="+", type=int, default=[6, 7])
    ap.add_argument("--budgets", nargs="+", default=["22", "40", "80"],
                    help="integers, and/or 'default' = the deployed budget (no explicit "
                         "max_docs, so each lane's adds_docs: applies)")
    ap.add_argument("--switch", nargs="+", default=["off", "on"], choices=["off", "on"])
    ap.add_argument("--lanes", nargs="+", default=list(DEFAULT_LANES))
    ap.add_argument("--source", default="benchmark", choices=["benchmark", "panel"])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--stop-after-failures", type=int, default=8)
    ap.add_argument("--out", default="logs/measure_discovery")
    ap.add_argument("--cache-dir", default=None,
                    help="persist every response here (opt-in) so a re-measurement does not "
                         "ask the portal again for a URL it already answered")
    args = ap.parse_args()

    out = ROOT_DIR / args.out
    out.mkdir(parents=True, exist_ok=True)
    meter = Meter(Path(args.cache_dir) if args.cache_dir else None)
    install(meter)
    budgets: list[int | None] = sorted(int(b) for b in args.budgets if b != "default")
    if "default" in args.budgets:
        budgets.append(None)
    rows, per_ind_rows, kept_rows, cand_rows = [], [], [], []
    stopped: dict[str, str] = {}
    for econ in args.economies:
        for pillar in args.pillars:
            gold = gold_laws(args.source, args.split, econ, pillar)
            for sw in args.switch:
                for budget in budgets:
                    if econ in stopped:
                        continue
                    lines: list[str] = []
                    net0 = sum(meter.network.values())
                    log0 = meter.logical
                    host0 = Counter(meter.logical_by_host)
                    t0 = time.time()
                    cands: list = []
                    try:
                        docs = run_one(econ, pillar, sw == "on", budget, set(args.lanes),
                                       meter, lines, cands)
                    except Exception as exc:          # noqa: BLE001 — report, do not hammer
                        stopped[econ] = f"{type(exc).__name__}: {exc}"
                        print(f"[stop] {econ}: {stopped[econ]}", flush=True)
                        continue
                    wall = time.time() - t0
                    m = match(econ, gold, docs)
                    mc = match(econ, gold, cands)
                    n_gold = len(m)
                    led = sum(1 for v in m.values() if v[0])
                    sup = sum(1 for v in m.values() if v[1])
                    blabel = budget if budget else "default"
                    tag = f"{econ}-P{pillar}-{sw}-{blabel}"
                    (out / f"{tag}.log").write_text("\n".join(lines), encoding="utf-8")
                    eff = next((ln for ln in lines if "(budget " in ln), "")
                    mb = re.search(r"\(budget (\d+)", eff)
                    by_host = meter.logical_by_host - host0
                    row = {"economy": econ, "pillar": pillar, "switch": sw, "budget": blabel,
                           "effective_budget": int(mb.group(1)) if mb else (
                               budget or _default_budget(econ, set(args.lanes))),
                           "docs": len(docs), "laws": law_units(docs),
                           "gold_pairs": n_gold, "gold_found": led, "gold_found_supp": sup,
                           "logical_requests": meter.logical - log0,
                           "network_requests": sum(meter.network.values()) - net0,
                           "requests_by_host": ";".join(f"{h}={n}" for h, n
                                                        in sorted(by_host.items())),
                           "wall_s": round(wall, 1)}
                    rows.append(row)
                    kept_ids = {id(d) for d in docs}
                    from backend.rdtii import instrument
                    for rank, d in enumerate(sorted(cands, key=lambda d: d.relevance_score,
                                                    reverse=True), 1):
                        one = match(econ, gold, [d])
                        cand_rows.append({
                            "economy": econ, "pillar": pillar, "switch": sw, "budget": blabel,
                            "rank": rank, "score": d.relevance_score,
                            "kept": int(id(d) in kept_ids or any(
                                k.source_url == d.source_url for k in docs)),
                            "status": instrument.classify(d.law_name or d.title).value,
                            "gold": ";".join(sorted({i for (i, _), v in one.items() if v[1]})),
                            "found_by": ",".join(d.found_by_indicators),
                            "title": (d.law_name or d.title)[:160], "url": d.source_url})
                    for ind in sorted({i for i, _ in m}):
                        got = [v for (i, _), v in m.items() if i == ind]
                        per_ind_rows.append({
                            "economy": econ, "pillar": pillar, "switch": sw, "budget": blabel,
                            "indicator": ind,
                            "docs_by_terms": sum(1 for d in docs if ind in d.found_by_indicators),
                            "gold": len(got), "found": sum(v[0] for v in got),
                            "found_supp": sum(v[1] for v in got)})
                    row["candidates"] = len(cands)
                    row["gold_in_candidates_supp"] = sum(1 for v in mc.values() if v[1])
                    for (ind, label), (a, b) in m.items():
                        kept_rows.append({"economy": econ, "pillar": pillar, "switch": sw,
                                          "budget": blabel, "indicator": ind, "gold_law": label,
                                          "found": int(a), "found_supp": int(b),
                                          "in_candidates_supp": int(mc[(ind, label)][1])})
                    print(json.dumps(row, ensure_ascii=False), flush=True)
                    if meter.failures_in_a_row >= args.stop_after_failures:
                        stopped[econ] = (f"{meter.failures_in_a_row} consecutive failed "
                                         f"requests — portal throttling or refusing")
                        print(f"[stop] {econ}: {stopped[econ]}", flush=True)
    for name, data in (("runs.csv", rows), ("per_indicator.csv", per_ind_rows),
                       ("gold_matches.csv", kept_rows), ("candidates.csv", cand_rows)):
        if data:
            with open(out / name, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(data[0]))
                w.writeheader()
                w.writerows(data)
    summary = {"network_by_host": dict(meter.network),
               "logical_by_host": dict(meter.logical_by_host), "stopped": stopped,
               "lanes": args.lanes, "gold_source": args.source, "split": args.split}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                                      encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
