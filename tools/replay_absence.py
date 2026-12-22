"""Replay the absence step (backend/pipeline/absence.py) over runs already on disk.

    python tools/replay_absence.py prepare --economies SG MN ID     # no model call, no portal
    python tools/replay_absence.py coverage --economies SG MN ID    # is the cited article asked about?
    python tools/replay_absence.py grade   --economies SG MN ID     # the local grader only
    python tools/replay_absence.py report  --economies SG MN ID     # ledger before / after

`prepare` re-extracts the documents the run fetched (their cached bodies, under TODAY's splitter),
recomputes the shipped shortlist, and stores provisions + shortlists. `grade` asks the absence
question for the indicators the run left without an accepted measure — and, unless
`--uncovered-only`, for the others too (`ABSENCE_ALONGSIDE_MEASURES`), so `report` can score both
settings from one set of answers. `report` adds the resulting rows to the run's own exported rows
and scores them with tools/stage_ledger.py.

HARD LIMITS on the self-hosted grader (its owner's rules, checked here, not left to the caller):
only between 18:00 and 07:00 local time — re-checked before EVERY request; at most 16 requests at
once; at most `--budget` over the life of the output directory (a ledger file counts every
request, across processes); the first refused or timed-out connection stops everything and leaves
a STOPPED file that later invocations honour. Answers are stored as they arrive, so a repeat
invocation never sends a question twice.

⚠ The provisions are today's extraction of the September documents, not the run's own (they were
not kept). `prepare` prints how many of the run's accepted provisions still exist by id.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.config import settings                                    # noqa: E402
from backend.pipeline import absence                                   # noqa: E402
from backend.pipeline.retrieval import Retrieved                       # noqa: E402
from backend.providers.llm_base import LLMTerminalError                # noqa: E402
from backend.rdtii import get_indicators                               # noqa: E402
from backend.schemas import (PLACEHOLDER_LAW_NAMES, DiscoveredDoc,     # noqa: E402
                             EvidenceMapping, Provision)
from tools import stage_ledger as sl                                   # noqa: E402

OUT = ROOT_DIR / "logs" / "absence_replay"
MAX_CONCURRENCY = 16
OPEN_HOUR, CLOSE_HOUR = 18, 7


def window_open(hour: int | None = None) -> bool:
    h = time.localtime().tm_hour if hour is None else hour
    return h >= OPEN_HOUR or h < CLOSE_HOUR


def _indicators():
    return [i for p in (6, 7) for i in get_indicators(p)]


def _run(econ: str, run_dir: str) -> dict:
    js = sl.find_runs([econ], [run_dir]).get(econ, (None, None))[1]
    if not js:
        raise SystemExit(f"no run JSON for {econ} in {run_dir}")
    return json.loads(Path(js).read_text(encoding="utf-8"))


def load_mappings(run: dict) -> list[EvidenceMapping]:
    """The run's mapping rows, placeholders dropped, as the pipeline would hold them."""
    out = []
    for m in run["mappings"]:
        if m["law_name"] in PLACEHOLDER_LAW_NAMES:
            continue
        keep = {k: v for k, v in m.items() if k in EvidenceMapping.model_fields}
        out.append(EvidenceMapping.model_validate(
            {**keep, "run_id": run["run"]["run_id"], "location_ref": m.get("location_reference")}))
    return out


def cmd_prepare(a) -> int:
    from backend.pipeline import extraction, retrieval_budget
    from backend.pipeline.mapping import _diverse_shortlist
    from backend.pipeline.ocr import get_document_text
    from backend.pipeline.orchestrator import _dedup_provisions_by_law
    from backend.providers import get_ocr_provider
    OUT.mkdir(parents=True, exist_ok=True)
    for econ in a.economies:
        run = _run(econ, a.run_dir)
        docs = [DiscoveredDoc.model_validate(d) for d in run["run"]["documents"]]
        # The remote page reader is never called from here; no document of these runs needs it.
        name = run["run"]["ocr_provider"]
        ocr = get_ocr_provider("mock" if name == "vlm" else name, economy=econ)
        provs = []
        for d in docs:
            raw, metrics = get_document_text(d, ocr_provider=ocr)
            provs += extraction.extract_provisions(d, raw, metrics)
        provs = _dedup_provisions_by_law(provs, docs, lambda _m: None)
        grade_all = len(provs) <= settings.grade_all_max_provisions
        k = len(provs) if grade_all else retrieval_budget.shortlist_size(econ, len(provs), 5)[0]
        short = {}
        for ind in _indicators():
            rs = _diverse_shortlist(ind.indicator_id, provs, k, settings.retrieve_per_law_k,
                                    lambda _m: None)
            short[ind.indicator_id] = [(r.provision.provision_id, r.score) for r in rs]
        ids = {p.provision_id for p in provs}
        acc = {m.provision_id for m in load_mappings(run)}
        (OUT / f"{econ}.json").write_text(json.dumps(
            {"run_id": run["run"]["run_id"], "k": k, "shortlists": short,
             "provisions": [p.model_dump(mode="json") for p in provs]}, ensure_ascii=False),
            encoding="utf-8")
        print(f"{econ}: {len(docs)} documents, {len(provs)} provisions (the run had "
              f"{run['run']['provisions_extracted']}); shortlist k={k}; {len(acc & ids)} of "
              f"{len(acc)} mapped provisions still present by id")
    return _plan(a)


def _load(econ: str, run_dir: str):
    f = OUT / f"{econ}.json"
    if not f.is_file():
        raise SystemExit(f"{f} is missing - run `prepare` first")
    d = json.loads(f.read_text(encoding="utf-8"))
    provs = [Provision.model_validate(p) for p in d["provisions"]]
    by = {p.provision_id: p for p in provs}
    short = {i: [Retrieved(by[pid], s, by[pid].verbatim_snippet, []) for pid, s in v]
             for i, v in d["shortlists"].items()}
    run = _run(econ, run_dir)
    docs = [DiscoveredDoc.model_validate(x) for x in run["run"]["documents"]]
    return provs, short, load_mappings(run), docs, run["run"]["run_id"]


class _Model:
    """What `find_absences` needs to know about the grader; the calls go through `ask`."""
    name = "local"
    model_version = settings.local_llm_model

    def suggested_concurrency(self) -> int:
        return MAX_CONCURRENCY


class Answers:
    """Every answer received, by the exact question. Append-only file, shared across runs."""

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        self.by = {}
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                self.by[r["key"]] = r["graded"]

    @staticmethod
    def key(system: str, user: str) -> str:
        return hashlib.sha1(f"{settings.local_llm_model}\x00{system}\x00{user}".encode()).hexdigest()

    def put(self, key: str, graded: dict) -> None:
        with self.lock, self.path.open("a", encoding="utf-8") as f:
            self.by[key] = graded
            f.write(json.dumps({"key": key, "graded": graded}, ensure_ascii=False) + "\n")


def _absences(econ, a, ask, alongside, log=lambda _m: None):
    provs, short, maps, docs, rid = _load(econ, a.run_dir)
    return absence.find_absences(rid, _indicators(), provs, maps, short, _Model(), docs=docs,
                                 alongside=alongside, ask=ask, log=log)


def _plan(a) -> int:
    """How many questions `grade` would send, without sending any."""
    ans = Answers(OUT / "answers.jsonl")
    total = 0
    for econ in a.economies:
        for label, alongside in (("no measure", False), ("+ alongside measures", True)):
            new, asked = set(), [0]

            def ask(system, user):
                asked[0] += 1
                k = ans.key(system, user)
                if k not in ans.by:
                    new.add(k)
                return {"basis": "none"}
            _absences(econ, a, ask, alongside)
            print(f"{econ} [{label}]: {asked[0]} questions, {len(new)} not answered yet")
            last = len(new)
        total += last
    print(f"to send in all: {total}")
    return 0


def cmd_grade(a) -> int:
    from tools.bench_local_grader import Guard, grade_call, make_client
    stop_file = OUT / "STOPPED"
    if stop_file.exists():
        print(f"[STOP] {stop_file}: {stop_file.read_text(encoding='utf-8').strip()}")
        return 2
    if not window_open():
        print(f"[STOP] {time.strftime('%H:%M')} is outside {OPEN_HOUR}:00-0{CLOSE_HOUR}:00")
        return 2
    guard, ans, client = Guard(OUT, a.budget), Answers(OUT / "answers.jsonl"), make_client()

    def ask(system, user):
        k = ans.key(system, user)
        if k in ans.by:
            return ans.by[k]
        if not window_open():
            guard.halt("the 18:00-07:00 window closed")
        res = grade_call(client, guard, system, user, "absence")
        if guard.stop.is_set() or res.get("skipped"):
            raise LLMTerminalError(guard.stop_reason or "budget used up", kind="stopped", hint="")
        if res.get("error"):
            raise RuntimeError(res["error"])
        g = res["graded"]
        if g and not g.get("_parse_error"):
            ans.put(k, g)
        return g

    t0 = time.time()
    for econ in a.economies:
        rows, rep = _absences(econ, a, ask, not a.uncovered_only, print)
        print(f"{econ}: {len(rows)} rows; asked {rep.asked}; read as imposing the measure "
              f"{rep.imposes}")
        if guard.stop.is_set():
            stop_file.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {guard.stop_reason}\n",
                                 encoding="utf-8")
            return 1
    print(f"{guard.used}/{a.budget} requests used, {time.time() - t0:.0f}s")
    return cmd_report(a)


def cmd_coverage(a) -> int:
    """How often the provision the analysts cite for an absence is among the questions asked.
    No model call: it measures the candidate rule, not the grader."""
    from collections import Counter
    head = ["economy", "absence items", "law read", "article read", "asked, no measure only",
            "calls", "asked, + alongside", "calls", "our measure rows cite that law"]
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    total, misses = [0] * 8, []
    for econ in a.economies:
        items = [i for i in sl.load_gold_items("benchmark", economies=[econ], pillars=[6, 7],
                                               splits=["dev"]) if i.kind == "absence"]
        provs, short, maps, _docs, _r = _load(econ, a.run_dir)
        by = {p.provision_id: p for p in provs}
        rows = {p.provision_id: sl._row("", p.law_name, p.law_number or "", p.article_section,
                                        p.source_url, econ=econ) for p in provs}
        cells = [len(items), 0, 0]
        cites = {}
        for it in items:
            k = sl.gold_key(it)
            law = {pid for pid, r in rows.items() if sl.same_law(k, r)}
            cites[it.item_id] = {pid for pid in law if sl._covers(k, rows[pid]["section"])}
            cells[1] += bool(law)
            cells[2] += bool(cites[it.item_id])
        for alongside in (False, True):
            asked, calls = {}, 0
            for ind, skip in absence.eligible_indicators(_indicators(), maps, None, alongside):
                got = absence.candidates(ind, short[ind.indicator_id], maps, by, skip,
                                         settings.absence_max_provisions)
                asked[ind.indicator_id] = {r.provision.provision_id for r in got}
                calls += len(got)
            hit = [it for it in items if cites[it.item_id] & asked.get(it.indicator_id, set())]
            cells += [len(hit), calls]
        # No candidate rule can reach these: the run accepted this law as IMPOSING the measure.
        filed = {i.indicator_id: s for i, s in
                 ((i, {absence._law_key(m.law_name) for m in absence._accepted(maps)
                       if m.indicator_id == i.indicator_id}) for i in _indicators())}
        cells.append(sum(1 for it in items if cites[it.item_id] and it not in hit and
                         {absence._law_key(by[p].law_name) for p in cites[it.item_id]}
                         <= filed[it.indicator_id]))
        misses += [it for it in items if cites[it.item_id] and it not in hit]
        total = [x + y for x, y in zip(total, cells)]
        print(f"| {econ} | " + " | ".join(map(str, cells)) + " |")
    print("| ALL | " + " | ".join(map(str, total)) + " |")
    print("read but not asked about, by indicator:",
          dict(sorted(Counter(i.indicator_id for i in misses).items())))
    return 0


def _as_ledger_row(m: EvidenceMapping) -> dict:
    return sl._row(m.indicator_id, m.law_name, m.law_number or "", m.article_section,
                   m.source_url, econ=m.economy.value, confidence=f"{m.confidence_score:.2f}",
                   finding="absence", status="exported")


def cmd_report(a) -> int:
    ans = Answers(OUT / "answers.jsonl")
    missing = [0]

    def ask(system, user):
        k = ans.key(system, user)
        if k not in ans.by:
            missing[0] += 1
            raise RuntimeError("not answered")
        return ans.by[k]

    runs = sl.find_runs(a.economies, [a.run_dir])
    base = sl.load_run_data(runs, a.economies)
    settings_ = {"before (the run as it was)": None, "after, ABSENCE_FINDINGS": False}
    if not a.uncovered_only:
        settings_["after, + ABSENCE_ALONGSIDE_MEASURES"] = True
    out = [f"# Absence replay - {' '.join(a.economies)} - {settings.local_llm_model}\n"]
    for label, alongside in settings_.items():
        data, calls = dict(base), 0
        if alongside is not None:
            for econ in a.economies:
                rows, rep = _absences(econ, a, ask, alongside)
                calls += rep.calls
                cited = {m.indicator_id for m in rows}
                acc, quar, docs = base[econ]
                data[econ] = ([r for r in acc if not (r.get("finding") == "bare_absence"
                                                      and r["indicator"] in cited)]
                              + [_as_ledger_row(m) for m in rows], quar, docs)
        for source in ("benchmark", "panel"):
            items = sl.load_gold_items(source, economies=a.economies, pillars=[6, 7],
                                       splits=["dev"] if source == "benchmark" else None)
            rows_ = sl.ledger_rows(items, runs, {}, data)
            out += [f"## {label} - {source}" + (f" ({calls} answers)" if calls else ""), "",
                    sl.kind_table(rows_), "", sl.guard_lines(sl.absence_guard(items, data)), ""]
    if missing[0]:
        out.append(f"WARNING: {missing[0]} question(s) have no stored answer; the figures are "
                   f"incomplete.")
    text = "\n".join(out)
    (OUT / "report.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("prepare", "plan", "coverage", "grade", "report"))
    ap.add_argument("--economies", nargs="+", default=["SG", "MN", "ID"])
    ap.add_argument("--run-dir", default="outputs/rt_0930")
    ap.add_argument("--budget", type=int, default=1200)
    ap.add_argument("--uncovered-only", action="store_true",
                    help="only indicators without an accepted measure (the shipped default)")
    a = ap.parse_args()
    # `plan` answers with a stand-in; none of it may reach the pipeline's own verdict cache.
    settings.grading_cache_enabled = False
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return {"prepare": cmd_prepare, "plan": _plan, "coverage": cmd_coverage,
            "grade": cmd_grade, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
