"""Probe FREE OpenRouter models as a second grader, through the shipped grading path.

Uses `mapping.SYSTEM` / `_user_prompt` / `_relevant` and `OpenRouterLLM`, over the frozen
bake-off cases. Two guards the stock provider does not have:

  * NO FAILOVER. `openrouter_fallback_enabled` is switched off, so a failed call is a failed
    call and no other model is asked.
  * Only ids priced 0/0 in the live catalogue are called, and the run stops if the key's
    usage figure rises above its starting value.

`--run-output` adds Thai and Mongolian rows read from stored submission CSVs at run time (the
bake-off has neither language). Those rows were accepted by an earlier grader and carry no
verified label, so they are reported as AGREEMENT with that grader, not as correctness.

    python tools/free_grader_probe.py --env-file <.env> --models a:free,b:free --limit 12 \
        --run-output <TH.csv> --run-output <MN.csv>
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import settings                                  # noqa: E402
from backend.pipeline.mapping import _relevant                       # noqa: E402
from backend.providers.llm_openrouter import OpenRouterLLM           # noqa: E402
from backend.rdtii import get_indicator                              # noqa: E402
from tools.bakeoff import _load_bench, _prompt_for                   # noqa: E402


RUN_ECONOMIES = {"Thailand": "TH", "Mongolia": "MN"}


def load_run_cases(paths: list[str], per_file: int) -> list[dict]:
    """Up to `per_file` TH/MN rows from each CSV, spread over indicators (one of each first)."""
    cases: list[dict] = []
    for path in paths:
        by_indicator: dict[str, list[dict]] = {}
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for n, row in enumerate(csv.DictReader(fh)):
                econ = RUN_ECONOMIES.get(row.get("Economy", ""))
                ind_id = (row.get("Indicator ID") or "").strip()
                if "." in ind_id:                       # "6.1" -> "P6-I1"
                    ind_id = "P{}-I{}".format(*ind_id.split(".", 1))
                text = (row.get("Verbatim Snippet") or "").strip()
                if not econ or not text or not row.get("Article / Section"):
                    continue
                if get_indicator(ind_id) is None:
                    continue
                by_indicator.setdefault(ind_id, []).append({
                    "id": f"{econ}-{n}", "economy": econ, "indicator_id": ind_id,
                    "law_name": row.get("Law Name", ""), "text": text,
                    "article_section": row["Article / Section"],
                    "source_url": row.get("Source URL", ""), "label": True})
        picked: list[dict] = []
        depth = 0
        while len(picked) < per_file and any(len(v) > depth for v in by_indicator.values()):
            picked += [v[depth] for _, v in sorted(by_indicator.items(),
                                             key=lambda kv: kv[0].split("-I")[::-1])   # P6, P7
                       if len(v) > depth]
            depth += 1
        cases += picked[:per_file]
    return cases


def _read_key(env_file: str) -> str:
    for line in Path(env_file).read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("OPENROUTER_API_KEY="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit("no OPENROUTER_API_KEY in that file")


def _get(path: str, key: str) -> dict:
    req = urllib.request.Request("https://openrouter.ai/api/v1/" + path,
                                 headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)["data"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env-file", required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--limit", type=int, default=12,
                    help="bake-off cases per model; the free tier may allow only 50 requests a day")
    ap.add_argument("--run-output", action="append", default=[],
                    help="a stored submission CSV to take TH/MN rows from (repeatable)")
    ap.add_argument("--per-file", type=int, default=4)
    args = ap.parse_args()

    key = _read_key(args.env_file)
    info = _get("key", key)          # raises on a dead key before anything is called
    start = info.get("usage", 0)
    print(f"usage before: {start}  free tier key: {info.get('is_free_tier')}")

    catalogue = {m["id"]: m["pricing"] for m in _get("models", key)}
    models = args.models.split(",")
    for m in models:
        p = catalogue.get(m)
        if not p or float(p["prompt"]) or float(p["completion"]) or float(p.get("request") or 0):
            raise SystemExit(f"refusing: {m} is not listed at price 0")

    settings.openrouter_rate_limit_retries = 2
    settings.openrouter_provider_order = ""
    settings.openrouter_fallback_enabled = False
    cases = _load_bench(args.limit) if args.limit else []
    run_cases = load_run_cases(args.run_output, args.per_file)
    if args.run_output and not run_cases:
        raise SystemExit("no usable TH/MN rows in the --run-output files")
    cases += [{**c, "run_row": True} for c in run_cases]

    for model in models:
        llm = OpenRouterLLM(key, model)
        right = agree = run_answered = parse_fail = errors = rate_limits = 0
        seconds: list[float] = []
        streak = 0
        for case in cases:           # sequential: the free tier allows 20 requests a minute
            system, user = _prompt_for(case)
            t0 = time.time()
            try:
                out = llm.complete_json(system, user)
            except Exception as e:   # noqa: BLE001 — counted, and a 429 pattern stops the model
                errors += 1
                if "429" in str(e):
                    rate_limits += 1
                    streak += 1
                if "402" in str(e) or streak >= 3:
                    break
                continue
            seconds.append(time.time() - t0)
            streak = 0
            if not out or out.get("_parse_error"):
                parse_fail += 1
            elif case.get("run_row"):
                run_answered += 1
                agree += int(bool(_relevant(out)))
            else:
                right += int(_relevant(out) == bool(case["label"]))
            time.sleep(max(0.0, 3.2 - seconds[-1]))
        med = statistics.median(seconds) if seconds else 0.0
        labelled = len(seconds) - run_answered - parse_fail
        print(f"{model}: correct {right}/{labelled} labelled, agrees with earlier run on "
              f"{agree}/{run_answered} TH/MN rows, {len(cases)} cases, "
              f"unparseable-or-truncated {parse_fail}, errors {errors}, 429 {rate_limits}, "
              f"median {med:.1f}s")
        now = _get("key", key).get("usage", 0)
        print(f"usage now: {now}")
        if now > start:
            raise SystemExit("usage rose; stopping")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
