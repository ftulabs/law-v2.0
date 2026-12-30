#!/usr/bin/env python3
"""Mark core evidence and extended reference in STORED results, without searching or grading again.

    python tools/mark_evidence_role.py outputs/rt_1229/IN_P67_*.json --out outputs/rt_1229_roles
    python tools/mark_evidence_role.py outputs/rt_1229/*_P67_*.json --plan      # count calls, ask nothing

For each run it writes into --out, under the run's own file name: the submission CSV (core rows),
`ExtendedReference_*.csv` (the rest, with the reason), `ByLaw_*.csv`, the JSON with the marks added,
and `_calls.json`. The scoring tools read that folder like any run folder. The stored files are
only read, so --out must be another folder.

The questions go to the local grader under the rules of tools/measured_run.py: allowed hours, at
most 16 requests in flight, four attempts each, no paid provider. When the host stops answering or
the hours end, the run in hand writes nothing; start the same command again and the answers already
given come from the cache.
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import measured_run as host  # noqa: E402

#: JSON name -> field of EvidenceMapping, where they differ
RENAMED = {"location_reference": "location_ref", "confidence_breakdown": "confidence",
           "ocr_quality": "ocr"}


def load(path: Path) -> tuple[dict, list]:
    """(the file's data, its rows as the pipeline holds them, in the same order)."""
    from backend import run_reach
    from backend.schemas import EvidenceMapping
    run_reach.refuse_set_aside(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for m in data["mappings"]:
        d = {RENAMED.get(k, k): v for k, v in m.items()}
        rows.append(EvidenceMapping.model_validate(
            {**{k: v for k, v in d.items() if k in EvidenceMapping.model_fields},
             "run_id": data["run"]["run_id"]}))
    return data, rows


def table(rows) -> str:
    from backend.evidence_role import is_accepted, is_reference
    by = defaultdict(list)
    for m in filter(is_accepted, rows):
        by[m.indicator_id].append(m)
    out = ["| indicator | rows | core | reference | laws | laws with a core row |", "|" + "---|" * 6]
    total = Counter()
    for ind, ms in sorted(by.items()):
        core = [m for m in ms if not is_reference(m)]
        line = [len(ms), len(core), len(ms) - len(core), len({m.law_name for m in ms}),
                len({m.law_name for m in core})]
        total.update(dict(enumerate(line)))
        out.append(f"| {ind} | " + " | ".join(map(str, line)) + " |")
    out.append("| ALL | " + " | ".join(str(total[i]) for i in range(5)) + " |")
    return "\n".join(out)


def write(data: dict, rows: list, stem: str, out: Path) -> None:
    from backend.export import export_by_law_csv, export_csv
    from backend.export.json_export import _summary
    from backend.schemas import RunMeta
    meta = RunMeta.model_validate(data["run"])
    export_csv(rows, meta.run_id, out, out_stem=stem, meta=meta)
    export_by_law_csv(rows, meta.run_id, out, out_stem=stem, meta=meta)
    for raw, m in zip(data["mappings"], rows):
        if m.evidence_role:
            raw.update(evidence_role=m.evidence_role, evidence_role_reason=m.evidence_role_reason,
                       notes=m.notes, review_status=m.review_status.value,
                       flag_for_review=m.review_status.value in ("pending_review", "quarantined"))
    data["summary"] = _summary(rows)
    (out / f"{stem}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False),
                                      encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("runs", nargs="+", help="run JSON files")
    ap.add_argument("--out")
    ap.add_argument("--plan", action="store_true", help="print the number of calls and stop")
    a = ap.parse_args(argv)
    files = [Path(f) for p in a.runs for f in (sorted(glob.glob(p)) or [p])
             if not f.endswith("_calls.json")]
    if not a.plan and not a.out:
        ap.error("--out is needed")
    out = Path(a.out) if a.out else None
    if out and any(f.resolve().parent == out.resolve() for f in files):
        ap.error("--out must not be the folder of the stored results")
    if not a.plan:
        if not host.window_open():
            print("[STOP] outside the hours the grading host may be used")
            return host.EXIT_WINDOW
        out.mkdir(parents=True, exist_ok=True)
        host.isolate(out)
        guard, _settings = host.install_guard()
        from backend.providers import get_llm_provider
        llm = get_llm_provider("local")
    from backend.console import enable_utf8_stdio
    from backend.pipeline import role_step
    enable_utf8_stdio()
    for f in files:
        data, rows = load(f)
        if a.plan:
            jobs = role_step.batches(rows)
            size = sum(len(role_step.user_prompt(*j)) + len(role_step.SYSTEM) for j in jobs)
            print(f"{f.name}: {sum(len(b) for b, _ in jobs)} accepted provisions, "
                  f"{len(jobs)} calls, {size:,} characters of prompt")
            continue
        before = Counter(guard.sent), Counter(guard.failed), Counter(guard.retried)
        print(f"\n## {f.stem}", flush=True)
        rep = role_step.mark_roles(rows, llm, lambda *x: print(*x, flush=True))
        if guard.halted:
            print(f"[STOP] halted ({guard.halted}); {f.stem} not written")
            return host.EXIT_WINDOW if guard.halted == "window" else host.EXIT_CONNECTION
        print(table(rows), flush=True)
        write(data, rows, f.stem, out)
        sent, failed, retried = (dict(now - was) for now, was in zip(
            (guard.sent, guard.failed, guard.retried), before))
        (out / f"{f.stem}_calls.json").write_text(json.dumps(
            {"economy": data["run"]["economy"], "sent": sent, "failed": failed, "retried": retried,
             "cached": rep.cached}, indent=1), encoding="utf-8")
        print(f"[roles] written to {out}; sent={sent} failed={failed} cached={rep.cached}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
