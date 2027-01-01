#!/usr/bin/env python3
"""End-to-end live runs on the team's own grading host, under its owner's rules, measured.

    python tools/measured_run.py night --economies SG MN ID CN MY IN TH AU RU --out outputs/rt_1222
    python tools/measured_run.py run   --economy SG --out outputs/rt_1222     # one economy
    python tools/measured_run.py table --before outputs/rt_0930 --after outputs/rt_1222

`run` is `batch_run.py --live --fresh --llm local` for one economy (pillars 6 and 7) with four
things added, none of which changes a parameter of the pipeline:

  · the paid providers cannot be reached: their keys are blanked in THIS process (environment
    variables win over `.env`), and the run refuses to start unless the grader is `local`;
  · HOST RULES, enforced per request, not per run: Monday to Friday only 18:00-07:00 local time,
    Saturday and Sunday all day, at most 16 requests in flight. A request that gets no answer is
    sent again after 5, 30 and 120 seconds; the run halts only when all four attempts fail;
  · a halted run EXPORTS NOTHING. The pipeline would finish and write "Not assessed" rows; that
    file looks like a result and is not one;
  · every request is counted by what it asked (grading / second-pass check / absence / other),
    with failures, into `<stem>_calls.json`.

The verdict cache is on, so a resumed run does not send a question twice (`cached` says how many
answers came from it). Working translations are off: nothing scored reads them. Rows go to the
run's own database under --out, not to the one the dashboard shows.

`night` runs the economies one after another. After a halt for lack of an answer it waits ten
minutes, asks `/v1/models`, and resumes the same economy, up to three times; after that the night
ends. It starts no economy after --last-start.

`--documents-from FOLDER ...` re-reads the documents of the newest run of the economy found in
those folders and asks no portal: a change to selection or grading is then measured on the same
laws.

A site that refuses us is left alone. Both switches below are off unless given, hold for this process
only, and leave the fetch layer as it is:
  --skip-hosts H ...       never request these hosts (they already refused); each skipped address
                           is logged once as a gap
  --stop-if-refused H ...  end the run, exporting nothing, the first time one of these listing
                           hosts answers 403, 429 or a throttle (`th_law_api` names a lane by its
                           log tag)

Each economy runs at below-normal priority with 4 compute threads, and `night` kills it when it
holds more than 12 GB of private memory. The watch is kept by the PARENT process: one inside the
run is starved, because a native OCR call keeps the interpreter lock while it allocates.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OPEN_HOUR, CLOSE_HOUR = 18, 7
MAX_IN_FLIGHT = 16
RETRY_WAITS = (5, 30, 120)          # seconds before the 2nd, 3rd and 4th attempt of one request
READ_TIMEOUT = 300                  # an answer takes well under a minute; a lost one never comes
MAX_TOKENS = 2000                   # of one answer; must fit in READ_TIMEOUT on a busy host
RESUMES, RESUME_WAIT = 3, 600       # of one economy, after a halt
EXIT_CONNECTION, EXIT_WINDOW, EXIT_REFUSED, EXIT_NOTHING_READ, EXIT_MEMORY = 3, 4, 5, 6, 7
EXIT_INCOMPLETE = 8
MAX_PRIVATE_GB, THREADS = 12.0, 4
PAID_KEYS = ("OPENROUTER_API_KEY", "VLM_OCR_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
             "GEMINI_API_KEY", "SERPER_API_KEY")


def weekend(day: int) -> bool:
    """`tm_wday`: Saturday and Sunday the host is ours all day (its owner, 2026-12-26)."""
    return day >= 5


def open_today(now=None) -> bool:
    """Dates the host's owner opened for the whole day, e.g. a holiday: HOST_OPEN_DATES=2027-01-01."""
    return time.strftime("%Y-%m-%d", now or time.localtime()) in \
        os.environ.get("HOST_OPEN_DATES", "").replace(",", " ").split()


def window_open(hour: int | None = None, day: int | None = None) -> bool:
    now = time.localtime()
    h = now.tm_hour if hour is None else hour
    if weekend(now.tm_wday if day is None else day) or (hour is None and open_today(now)):
        return True
    return h >= OPEN_HOUR or h < CLOSE_HOUR


def isolate(out: Path) -> None:
    """Environment of a measured run. Must be called before `backend.config` is imported."""
    if "backend.config" in sys.modules:
        raise RuntimeError("backend.config is already loaded; the settings would not apply")
    for k in PAID_KEYS:
        os.environ[k] = ""
    os.environ.update(LLM_PROVIDER="local", VLM_OCR_AUTO_FALLBACK="false",
                      GRADING_CACHE_ENABLED="true", TRANSLATION_ENABLED="false",
                      LOCAL_LLM_MAX_TOKENS=str(MAX_TOKENS),
                      DATABASE_URL=f"sqlite:///{(out / 'runs.db').resolve().as_posix()}")


# ─────────────────────────── the guard ───────────────────────────
class SharedSlots:
    """`limit` places counted over every process that names the same folder (`LLM_SLOTS_DIR`), so
    that two runs side by side still send the host no more than one run may. A place is a lock on a
    file: the system frees it when its process dies."""

    def __init__(self, folder: str, limit: int, sleep=time.sleep):
        from filelock import FileLock
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.files = [str(Path(folder) / f"slot{i:02d}.lock") for i in range(limit)]
        self.lock_type, self.sleep = FileLock, sleep
        self.held = threading.local()

    def __enter__(self):
        from filelock import Timeout
        while True:
            for f in random.sample(self.files, len(self.files)):
                lock = self.lock_type(f, timeout=0)
                try:
                    lock.acquire()
                except Timeout:
                    continue
                self.held.lock = lock
                return self
            self.sleep(0.2)

    def __exit__(self, *_):
        self.held.lock.release()


class HostGuard:
    """Wraps a provider's `complete_json` with the host's rules and counts what went through."""

    def __init__(self, terminal, is_connection_error, kinds: dict[str, str] | None = None,
                 clock=window_open, limit: int = MAX_IN_FLIGHT, sleep=time.sleep):
        self.terminal, self.is_connection_error = terminal, is_connection_error
        self.kinds, self.clock, self.sleep = kinds or {}, clock, sleep
        self.slots, self.lock = threading.BoundedSemaphore(limit), threading.Lock()
        folder = os.environ.get("LLM_SLOTS_DIR", "").strip()
        self.shared = SharedSlots(folder, limit) if folder else contextlib.nullcontext()
        self.halted = ""                     # "" | "connection" | "window"
        self.detail = ""
        self.sent, self.failed, self.retried = Counter(), Counter(), Counter()

    def _halt(self, why: str, detail: str) -> None:
        with self.lock:
            if not self.halted:
                self.halted, self.detail = why, detail
                print(f"[STOP] {time.strftime('%H:%M:%S')} {why}: {detail}", flush=True)

    def _refuse(self):
        raise self.terminal(f"host guard: {self.halted} ({self.detail})", kind=self.halted, hint="")

    def wrap(self, call):
        def guarded(system: str, user: str):
            kind = self.kinds.get(system, "other")
            # The slot is kept while waiting, so a host in trouble is asked less, not more.
            with self.slots, self.shared:
                for wait in (*RETRY_WAITS, None):
                    if not self.halted and not self.clock():
                        self._halt("window", f"the {OPEN_HOUR}:00-0{CLOSE_HOUR}:00 window closed")
                    if self.halted:
                        self._refuse()
                    with self.lock:
                        self.sent[kind] += 1
                    try:
                        got = call(system, user)
                        break
                    except Exception as e:  # noqa: BLE001 — classified, counted, re-raised
                        lost = self.is_connection_error(e)
                        with self.lock:
                            if not lost or wait is None:
                                self.failed[kind] += 1
                            else:
                                self.retried[kind] += 1
                        if not lost:
                            raise
                        what = f"{type(e).__name__}: {e}"[:200]
                        if wait is None:
                            self._halt("connection", what)
                            self._refuse()
                        print(f"[retry] {time.strftime('%H:%M:%S')} {kind}: {what}; "
                              f"again in {wait}s", flush=True)
                        self.sleep(wait)
                if not got or got.get("_parse_error"):
                    with self.lock:
                        self.failed[kind] += 1
                return got
        return guarded


def _is_connection_error(e: Exception) -> bool:
    import openai
    return isinstance(e, (openai.APIConnectionError, openai.APITimeoutError)) \
        or getattr(e, "status_code", None) in (502, 503, 504)


def install_guard():
    """Every LocalLLM built in this process goes through one guard. → (guard, settings)"""
    from backend.config import settings
    from backend.pipeline import absence, mapping, role_step, screen
    from backend.providers import llm_local
    from backend.providers.llm_base import LLMTerminalError
    if settings.llm_provider != "local" or settings.openrouter_api_key or settings.vlm_ocr_api_key:
        raise SystemExit("refusing to start: a paid provider is still configured")
    guard = HostGuard(LLMTerminalError, _is_connection_error, {
        mapping.grading_system(mapping.grader_prompt_version()): "grading",
        mapping.VERIFY_SYSTEM: "check", absence.SYSTEM: "absence", screen.SYSTEM: "screen",
        role_step.SYSTEM: "evidence role"})
    init = llm_local.LocalLLM.__init__

    def patched(self, *a, **k):
        init(self, *a, **k)
        urls = [self._url_of[id(c)] for c in self._clients]
        self._clients = [c.with_options(max_retries=0, timeout=llm_local._timeout(READ_TIMEOUT))
                         for c in self._clients]
        self._url_of = {id(c): u for c, u in zip(self._clients, urls)}
        self._reset_rotation()
        self.complete_json = guard.wrap(self.complete_json)
    llm_local.LocalLLM.__init__ = patched
    return guard, settings


# ─────────────────────────── sites that refuse us ───────────────────────────
_REFUSAL = re.compile(r"\] (?:403|429|202) len|HTTP (?:403|429)\b|\(status (?:403|429|202)\)|'(?:403|429) |BOT CHALLENGE")


def skip_hosts(hosts, log) -> None:
    """Refuse `hosts` (exact names) at the gate every fetch asks first, `robots.allowed`."""
    from urllib.parse import urlparse
    from backend.pipeline import robots
    names, ask, told = {h.lower() for h in hosts}, robots.allowed, set()

    def allowed(url, *a, **k):
        if (urlparse(url).hostname or "").lower() not in names:
            return ask(url, *a, **k)
        if url not in told:
            told.add(url)
            log(f"[gap] not requested, this host refused us earlier: {url}")
        return False, "host skipped for this run: it refused us earlier"
    robots.allowed = allowed


def refused_by(line: str, hosts) -> str | None:
    """The listing host (or lane tag) that this log line says has refused us."""
    if not _REFUSAL.search(line):
        return None
    return next((h for h in hosts if f"//{h}" in line or f"[{h}]" in line), None)


def here(path: str | None) -> str | None:
    """A cached body under THIS checkout: the earlier run may have been mounted elsewhere."""
    from backend.config import settings
    if not path or Path(path).is_file():
        return path
    moved = settings.cache_path / re.split(r"[\\/]", path)[-1]
    return str(moved) if moved.is_file() else path


def documents_of(folders, ec: str) -> dict:
    """The documents of the newest run of `ec` in `folders`, for `run_pipeline` to read again from
    the cache: no portal is asked, so two runs differ only in what the code does with the text."""
    if not folders:
        return {}
    from backend.schemas import RunMeta
    from tools.stage_ledger import find_runs
    found = find_runs([ec], folders).get(ec)
    if not found or not found[1]:
        raise SystemExit(f"no finished run of {ec} in {folders}")
    meta = RunMeta.model_validate(json.loads(Path(found[1]).read_text(encoding="utf-8"))["run"])
    for d in meta.documents:
        d.local_path = here(d.local_path)
        d.volumes = [here(v) if isinstance(v, str) else v for v in d.volumes]
    print(f"[measured] {ec}: the {len(meta.documents)} documents of {found[1]}", flush=True)
    return {"reuse_documents": meta.documents, "first_reach": meta.reach}


# ─────────────────────────── one economy ───────────────────────────
def cmd_run(a) -> int:
    from datetime import datetime, timezone
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if not window_open():
        print(f"[STOP] {time.strftime('%H:%M')} is outside the window")
        return EXIT_WINDOW
    isolate(out)
    from backend.console import enable_utf8_stdio
    enable_utf8_stdio()
    guard, settings = install_guard()
    from backend import run_reach
    from backend.export import export_by_law_csv, export_csv, export_json
    from backend.pipeline import grade_cache
    from backend.pipeline.orchestrator import run_pipeline
    from backend.rdtii.selection import choose, tag
    from main import parse_economy
    econ = parse_economy(a.economy)
    print(f"[measured] {econ.value} started {time.strftime('%Y-%m-%d %H:%M:%S')} grader="
          f"{settings.llm_provider}/{settings.local_llm_model} absence={settings.absence_findings}/"
          f"{settings.absence_alongside_measures}", flush=True)

    def log(*x):
        print(*x, flush=True)
        host = refused_by(" ".join(map(str, x)), a.stop_if_refused)
        if host:
            print(f"[STOP] {host} refused us; {econ.value} ends here, nothing exported. "
                  f"sent={dict(guard.sent)}", flush=True)
            os._exit(EXIT_REFUSED)      # from any thread, before the next request leaves
    skip_hosts(a.skip_hosts, log)
    # Pillars 6 and 7, or the single indicators asked for.
    pillars, only = choose([] if a.indicator else [6, 7], a.indicator)
    result = run_pipeline(econ, pillars, **({"indicators": only} if only else {}), use_samples=False, llm_provider="local",
                          log=log, use_result_cache=False, **documents_of(a.documents_from, econ.value))
    if guard.halted:
        print(f"[measured] {econ.value} HALTED ({guard.halted}); nothing exported. "
              f"sent={dict(guard.sent)}", flush=True)
        return EXIT_WINDOW if guard.halted == "window" else EXIT_CONNECTION
    if result.meta.llm_provider != "local":
        print(f"[measured] the run used '{result.meta.llm_provider}', not the local grader; "
              f"nothing exported")
        return 1
    reach = run_reach.of(result.meta)
    if reach.state == run_reach.NOT_RUN:
        print(f"[measured] {econ.value}: {reach.reason} Nothing exported", flush=True)
        return EXIT_NOTHING_READ
    stem = f"{econ.value}_{tag(pillars, only)}_{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    export_csv(result.mappings, result.meta.run_id, out, out_stem=stem, meta=result.meta)
    export_by_law_csv(result.mappings, result.meta.run_id, out, out_stem=stem, meta=result.meta)
    export_json(result, out, out_stem=stem)
    stats = getattr(grade_cache, "_stats", {})
    (out / f"{stem}_calls.json").write_text(json.dumps(
        {"economy": econ.value, "sent": dict(guard.sent), "failed": dict(guard.failed),
         "retried": dict(guard.retried),
         "cached": stats.get("hit", 0), "seconds": result.meta.processing_time_seconds},
        indent=1), encoding="utf-8")
    print(f"[measured] {econ.value} done -> {stem} sent={dict(guard.sent)} "
          f"failed={dict(guard.failed)} retried={dict(guard.retried)} cached={stats.get('hit', 0)}", flush=True)
    if reach.state == run_reach.INCOMPLETE:
        # Its files are named so that the scoring tools do not pick them up.
        print(f"[measured] {econ.value} NOT TO BE SCORED. {reach.reason}", flush=True)
        return EXIT_INCOMPLETE
    return 0


# ─────────────────────────── the machine it runs on ───────────────────────────
def private_gb(pid: int) -> float:
    """Private memory of a process and its children."""
    import psutil
    try:
        top = psutil.Process(pid)
        family = [top, *top.children(recursive=True)]
    except psutil.NoSuchProcess:
        return 0.0
    total = 0
    for x in family:
        try:
            m = x.memory_info()
            total += getattr(m, "private", m.rss)
        except psutil.Error:
            pass
    return total / 2 ** 30


def run_watched(cmd, out, env, limit_gb: float = MAX_PRIVATE_GB, every: float = 1.0) -> int:
    """`cmd` at low priority under a memory limit → its exit code, or EXIT_MEMORY."""
    import psutil
    env = {**env, **{k: str(THREADS) for k in (
        "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")}}
    low = {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
    child, peak = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT, env=env,
                                   **low), 0.0
    while True:
        try:
            rc = child.wait(timeout=every)
            print(f"[night] peak private memory {peak:.1f} GB", flush=True)
            return rc
        except subprocess.TimeoutExpired:
            peak = max(peak, private_gb(child.pid))
        if peak > limit_gb:
            print(f"[STOP] {peak:.1f} GB of private memory, limit {limit_gb:g} GB", flush=True)
            for x in [*psutil.Process(child.pid).children(recursive=True), child]:
                x.kill()
            child.wait()
            return EXIT_MEMORY


# ─────────────────────────── the night ───────────────────────────
def probe() -> bool:
    """One GET of /v1/models."""
    import urllib.request
    from backend.config import settings
    url = settings.local_llm_base_url.split(",")[0].strip().rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return settings.local_llm_model in r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        print(f"[night] probe failed: {type(e).__name__}: {e}", flush=True)
        return False


def may_start(last_start: str, now=None) -> bool:
    now = now or time.localtime()
    h, m = map(int, last_start.split(":"))
    t = now.tm_hour * 60 + now.tm_min
    if open_today(now):
        return True
    if now.tm_wday == 5 or (now.tm_wday == 6 and t < OPEN_HOUR * 60):
        return True                                     # the window stays open past midnight
    return t >= OPEN_HOUR * 60 or t < h * 60 + m


def run_night(economies, last_start, start_one, probe_=probe, sleep=time.sleep,
              allowed=may_start) -> dict[str, str]:
    """{economy: outcome}. `start_one(ec)` → exit code; the resume rule lives here."""
    done: dict[str, str] = {}
    for n, ec in enumerate(economies):
        if not allowed(last_start):
            done.update({e: "not started: too late" for e in economies[n:]})
            break
        rc, resumes = start_one(ec), 0
        while rc == EXIT_CONNECTION and resumes < RESUMES:
            resumes += 1
            sleep(RESUME_WAIT)
            if not allowed(last_start):
                break
            if probe_():
                rc = start_one(ec)
        if rc == 0 and resumes:
            done[ec] = f"done after {resumes} resume(s)"
            continue
        done[ec] = {0: "done", EXIT_CONNECTION: "halted: connection error",
                    EXIT_WINDOW: "halted: window closed",
                    EXIT_REFUSED: "stopped: a listing host refused us",
                    EXIT_NOTHING_READ: "not run: discovery reached no legal text",
                    EXIT_INCOMPLETE: "incomplete: the portal refused part of the law; not scored",
                    EXIT_MEMORY: "not run: memory"}.get(rc, f"failed (exit {rc})")
        if rc in (EXIT_CONNECTION, EXIT_WINDOW):
            done.update({e: "not started: " + done[ec] for e in economies[n + 1:]})
            break
    return done


def cmd_night(a) -> int:
    logs = Path(a.logs)
    logs.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

    def start_one(ec: str) -> int:
        print(f"[night] {time.strftime('%H:%M:%S')} start {ec}", flush=True)
        with (logs / f"{ec}.log").open("a", encoding="utf-8") as f:
            rc = run_watched([sys.executable, __file__, "run", "--economy", ec, "--out", a.out,
                              "--skip-hosts", *a.skip_hosts,
                              "--documents-from", *a.documents_from,
                              *(["--indicator", *a.indicator] if a.indicator else []),
                              "--stop-if-refused", *a.stop_if_refused], f, env)
        print(f"[night] {time.strftime('%H:%M:%S')} {ec} exit {rc}", flush=True)
        if rc == 0 and not a.indicator:     # the ledger reads whole runs of pillars 6 and 7
            with (logs / f"{ec}_ledger.log").open("w", encoding="utf-8") as f:
                run_watched([sys.executable, str(ROOT / "tools" / "stage_ledger.py"),
                             "--source", "benchmark", "--split", "dev", "--economies", ec,
                             "--run-dir", a.out, "--out-dir", str(logs), "--detail"], f, env)
        return rc

    outcome = run_night([e.upper() for e in a.economies], a.last_start, start_one)
    (logs / "night.json").write_text(json.dumps(outcome, indent=1), encoding="utf-8")
    print("[night] " + "; ".join(f"{e}: {o}" for e, o in outcome.items()), flush=True)
    return 0


# ─────────────────────────── the table ───────────────────────────
_LOST = re.compile(r"\[warn\] (\d+) of (\d+) LLM call|\[warn\] absence step: (\d+) call")


def lost_calls(log_text: str) -> int:
    """Grading and absence calls the run's own log says it lost (its LAST attempt)."""
    tail = log_text.rsplit("[measured]", 2)
    text = tail[1] if len(tail) == 3 else log_text
    return sum(int(m.group(1) or m.group(3)) for m in _LOST.finditer(text))


def quote_check(json_path: Path) -> dict[str, int]:
    """How the submitted rows' snippets sit in their documents ("Check the quote"), from the
    cached bodies: {"exact": n, …}. Rows whose document has no cached body are "no document"."""
    from backend.config import settings
    from backend.pipeline import extraction
    from backend.pipeline.ocr import get_document_text
    from backend.providers import get_ocr_provider
    from backend.schemas import PLACEHOLDER_LAW_NAMES, SUBMITTABLE_STATUSES, DiscoveredDoc
    from frontend import quote_locator
    settings.vlm_ocr_auto_fallback = False
    run = json.loads(json_path.read_text(encoding="utf-8"))
    docs = {d["doc_id"]: DiscoveredDoc.model_validate(d) for d in run["run"]["documents"]}
    ocr, views, out = None, {}, Counter()
    for m in run["mappings"]:
        if m["law_name"] in PLACEHOLDER_LAW_NAMES or m["review_status"] not in SUBMITTABLE_STATUSES:
            continue
        doc_id = (m.get("provision_id") or "").split("#")[0]
        doc = docs.get(doc_id)
        if not doc or not doc.local_path or not Path(doc.local_path).is_file():
            out["no document"] += 1
            continue
        if doc_id not in views:
            ocr = ocr or get_ocr_provider("mock", economy=run["run"]["economy"])
            views[doc_id] = extraction.source_view(doc, get_document_text(doc, ocr_provider=ocr)[0])
        out[quote_locator.locate(m["verbatim_snippet"], views[doc_id]).status] += 1
    return dict(out)


def run_stats(csv_path: str, json_path: str | None) -> dict:
    run = json.loads(Path(json_path).read_text(encoding="utf-8"))
    st = Counter(m["review_status"] for m in run["mappings"])
    absent = sum(1 for m in run["mappings"] if m.get("finding") == "absence"
                 and m["law_name"] != "No provision found")
    calls = Path(csv_path[:-4] + "_calls.json")
    c = json.loads(calls.read_text(encoding="utf-8")) if calls.is_file() else None
    return {"docs": len(run["run"]["documents"]), "provisions": run["run"]["provisions_extracted"],
            "rows": len(run["mappings"]), "auto": st["auto_accepted"],
            "pending": st["pending_review"], "quarantined": st["quarantined"], "absence": absent,
            "minutes": round(run["run"]["processing_time_seconds"] / 60, 1), "calls": c}


def cmd_table(a) -> int:
    os.environ["DATABASE_URL"] = os.environ.get("DATABASE_URL", "")
    from backend.console import enable_utf8_stdio
    from tools import stage_ledger as sl
    enable_utf8_stdio()
    econs = [e.upper() for e in a.economies]
    after = sl.find_runs(econs, [a.after])
    econs = [e for e in econs if e in after]
    items = sl.load_gold_items("benchmark", splits=["dev"], economies=econs, pillars=[6, 7])
    for label, d in (("BEFORE", a.before), ("AFTER", a.after)):
        runs = sl.find_runs(econs, [d])
        data = sl.load_run_data(runs, econs)
        rows = sl.ledger_rows(items, runs, {}, data)
        print(f"\n## {label} - {d}\n\n{sl.kind_table(rows)}\n\n"
              f"{sl.guard_lines(sl.absence_guard(items, data))}\n")
        head = ["economy", "docs", "provisions", "rows", "auto", "pending", "quarantined",
                "cited absence", "minutes", "calls sent", "cached", "calls failed", "lost (log)",
                "quote check"]
        print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
        for e in econs:
            if e not in runs:
                continue
            s = run_stats(*runs[e])
            log = Path(a.logs) / f"{e}.log"
            c = s["calls"] or {}
            q = quote_check(Path(runs[e][1])) if not a.no_quotes else {}
            print("| " + " | ".join(str(x) for x in (
                e, s["docs"], s["provisions"], s["rows"], s["auto"], s["pending"],
                s["quarantined"], s["absence"], s["minutes"],
                " ".join(f"{k}={v}" for k, v in c.get("sent", {}).items()) or "-",
                c.get("cached", "-"), c.get("failed", "-"),
                lost_calls(log.read_text(encoding="utf-8", errors="replace"))
                if label == "AFTER" and log.is_file() else "-",
                " ".join(f"{k}={v}" for k, v in sorted(q.items())) or "-")) + " |", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    nine = "SG MN ID CN MY IN TH AU RU".split()
    r = sub.add_parser("run")
    r.add_argument("--economy", required=True)
    r.add_argument("--out", default="outputs/rt_1222")
    n = sub.add_parser("night")
    n.add_argument("--economies", nargs="+", default=nine)
    n.add_argument("--out", default="outputs/rt_1222")
    n.add_argument("--logs", default="logs/rt_1222")
    n.add_argument("--last-start", default="05:30")
    for x in (r, n):
        x.add_argument("--documents-from", nargs="*", default=[],
                       help="folders of an earlier run: grade its documents again, ask no portal")
        x.add_argument("--indicator", nargs="+", default=None, metavar="ID",
                       help="only these, as 6.4 or P6-I4 (default: all of pillars 6 and 7)")
        x.add_argument("--skip-hosts", nargs="*", default=[])
        x.add_argument("--stop-if-refused", nargs="*", default=[])
    t = sub.add_parser("table")
    t.add_argument("--economies", nargs="+", default=nine)
    t.add_argument("--before", default="outputs/rt_0930")
    t.add_argument("--after", default="outputs/rt_1222")
    t.add_argument("--logs", default="logs/rt_1222")
    t.add_argument("--no-quotes", action="store_true")
    a = ap.parse_args()
    return {"run": cmd_run, "night": cmd_night, "table": cmd_table}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
