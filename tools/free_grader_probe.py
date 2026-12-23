"""Probe FREE OpenRouter models as a second grader, through the shipped grading path.

Uses `mapping.SYSTEM` / `_user_prompt` / `_relevant` and `OpenRouterLLM`, over the frozen
bake-off cases. Two guards the stock provider does not have:

  * NO FAILOVER. `OpenRouterLLM` falls over to a PAID pool when a model fails, including a
    429 that outlasted its retries. Here the candidate list is the requested model only.
  * Only ids priced 0/0 in the live catalogue are called, and the run stops if the key's
    usage figure rises above its starting value.

    python tools/free_grader_probe.py --env-file <.env> --models a:free,b:free --limit 12
"""
from __future__ import annotations

import argparse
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
from tools.bakeoff import _load_bench, _prompt_for                   # noqa: E402


class _NoFailover(OpenRouterLLM):
    def _candidates(self) -> list[str]:
        return [self._chosen]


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
                    help="cases per model; the free tier may allow only 50 requests a day")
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
    cases = _load_bench(args.limit)

    for model in models:
        llm = _NoFailover(key, model)
        right = parse_fail = errors = rate_limits = 0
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
            else:
                right += int(_relevant(out) == bool(case["label"]))
            time.sleep(max(0.0, 3.2 - seconds[-1]))
        med = statistics.median(seconds) if seconds else 0.0
        print(f"{model}: correct {right}/{len(seconds)} answered of {len(cases)}, "
              f"unparseable-or-truncated {parse_fail}, errors {errors}, 429 {rate_limits}, "
              f"median {med:.1f}s")
        now = _get("key", key).get("usage", 0)
        print(f"usage now: {now}")
        if now > start:
            raise SystemExit("usage rose; stopping")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
