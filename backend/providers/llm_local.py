"""Self-hosted / local LLM provider (OpenAI-compatible endpoint).

Works with any server that speaks the OpenAI Chat Completions API — Ollama, vLLM,
LM Studio, llama.cpp server, LocalAI, text-generation-webui. Point `base_url` at the
server's `/v1` and pick a model it serves; the mapper is unchanged.

base_url / model / api_key come from env/.env/secrets/dashboard — never hardcoded.
Ollama (the common case) ignores the key, so it may be left empty.

`base_url` may name SEVERAL nodes, comma-separated, when a cluster serves one model from
interchangeable replicas. Calls are handed out round-robin. Grading is the only thing that
spends real time here — one economy on one pillar is hundreds of calls — and the nodes hold
no per-request state, so there is nothing to schedule beyond taking the next one.
"""
from __future__ import annotations

import itertools
import threading
import time
from typing import Any

from ..config import settings

from .llm_base import LLMProvider, LLMTerminalError

#: How long a failed node sits out before it is offered work again. See `_quarantine`.
QUARANTINE_SECONDS = 300.0


def parse_base_urls(raw: str | None) -> list[str]:
    """Split a comma-separated endpoint list, dropping blanks left by a trailing comma."""
    return [u.strip().rstrip("/") for u in (raw or "").split(",") if u.strip()]


def _timeout(read_seconds: float):
    """Separate the handshake budget from the answer budget.

    A grading call legitimately takes minutes, so the read timeout has to be generous. The
    CONNECT timeout must not inherit that: a node that has left the tailnet never answers the
    SYN, so a single connect budget of 600s is a node that costs ten minutes to discover is
    gone. Falls back to the plain float if httpx is somehow unavailable, which only restores
    the previous behaviour rather than failing the provider.
    """
    try:
        import httpx                                            # noqa: PLC0415
    except ImportError:                                         # pragma: no cover
        return read_seconds
    connect = max(0.5, float(settings.local_llm_connect_timeout_seconds))
    return httpx.Timeout(read_seconds, connect=connect)


def _root_of(base_url: str) -> str:
    """The server's own root. `/props` and `/metrics` sit BESIDE the OpenAI surface, not in it."""
    root = base_url.rstrip("/")
    return root[: -len("/v1")] if root.endswith("/v1") else root


def _get(url: str, timeout: float = 6.0) -> str | None:
    """A short, failure-tolerant GET. Probing must never be what delays a run."""
    import urllib.request                                          # noqa: PLC0415
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read(200_000).decode("utf-8", "replace")
    except Exception:                                              # noqa: BLE001
        return None


def _probe_concurrency(base_url: str) -> int | None:
    """How many grading calls to keep in flight at this server, or None if it does not say.

    Two engines answer, and they answer differently, so both are asked:

    llama.cpp publishes `total_slots` on `/props` — a HARD count, fixed by `--parallel` at
    startup. A server started without it reports 1 and queues everything else, so the number is
    exactly the useful thread count and there is nothing to measure.

    vLLM publishes no such field: it batches continuously and the ceiling is whatever the
    scheduler can fit in KV cache, which it will not state. So the number here is MEASURED
    rather than read. Against the deploy host's own vLLM (Qwen3.6-35B-A3B-AWQ), the run's real
    prompt, 2026-09-18:

        threads    2      4      8     16     32     64
        calls/s  0.80   1.33   2.36   4.02   5.03   4.09

    It climbs to 32 and turns over by 64 — past the peak the scheduler is holding more requests
    than it can keep resident, and queueing time is added for no throughput. 32 is the peak and
    it is what `local_llm_vllm_concurrency` defaults to.
    """
    import json                                                    # noqa: PLC0415

    root = _root_of(base_url)

    props = _get(root + "/props")
    if props:
        try:
            slots = json.loads(props).get("total_slots")
        except ValueError:
            slots = None
        if isinstance(slots, int) and slots > 0:
            # One queued request per slot, so a slot is never idle across the HTTP round trip.
            return slots + 1

    # vLLM's Prometheus surface is the reliable tell: `/v1/models` says `owned_by: vllm` only
    # for models it happens to label that way, whereas these counters exist on every build.
    metrics = _get(root + "/metrics")
    if metrics and "vllm:num_requests_running" in metrics:
        return max(1, int(settings.local_llm_vllm_concurrency))
    return None


class LocalLLM(LLMProvider):
    name = "local"
    # Class-level defaults so an instance built without `__init__` (tests do) still preflights.
    _preflight_lock = threading.Lock()
    _preflight_error: str | None = None
    _preflight_done = False

    def __init__(self, base_url: str, model: str, api_key: str = "",
                 timeout: float | None = None):
        from openai import OpenAI

        urls = parse_base_urls(base_url)
        if not urls:
            raise ValueError(
                "LLM_PROVIDER=local requires LOCAL_LLM_BASE_URL "
                "(e.g. http://gpu-lab:11434/v1 for Ollama, or a comma-separated list "
                "of nodes serving the same model)"
            )
        read_timeout = (timeout if timeout is not None
                        else settings.local_llm_timeout_seconds)
        self._clients = [
            OpenAI(
                base_url=u,
                api_key=api_key or "not-needed",  # Ollama ignores it; the SDK requires non-empty
                max_retries=1,
                timeout=_timeout(read_timeout),
            )
            for u in urls
        ]
        self._url_of = {id(c): u for c, u in zip(self._clients, urls)}
        self._lock = threading.Lock()
        self._benched: dict[int, tuple[Any, float]] = {}   # id(client) -> (client, benched at)
        self._slots: dict[str, int | None] | None = None   # url -> total_slots, probed once
        self._preflight_lock = threading.Lock()
        self._preflight_error: str | None = None
        self._preflight_done = False
        self._reset_rotation()
        self.model_version = model

    def _served_ids(self, client) -> list[str] | None:
        """The model ids a node says it serves, or None when it did not answer the question.

        None covers every way of not knowing — unreachable, no `/v1/models` route, a stub
        client in a test — because the preflight may only REFUSE on a positive answer that
        leaves the configured id out. Anything else falls through to the normal call path,
        which already handles a dead node.
        """
        try:
            page = client.with_options(timeout=10.0, max_retries=0).models.list()
            ids = [getattr(m, "id", None) for m in getattr(page, "data", page)]
        except Exception:                                          # noqa: BLE001
            return None
        ids = [i for i in ids if isinstance(i, str)]
        return ids or None

    def _preflight(self) -> None:
        """Refuse the run on its first call when a node does not serve the configured model.

        Added 2026-12-19, when the team's vLLM host was switched from Qwen3.6-35B-A3B to
        Qwen4-35B-A3B and `.env` still named the old id. vLLM answers 404 for an unknown model,
        the call raises an ordinary exception, and `mapping` only trips its breaker after
        `mapping_failure_breaker` (25) consecutive failures — then completes the run with
        "Not assessed" rows. A configuration typo cost 25 calls and a finished-looking CSV.

        One `/v1/models` request per node, once per provider instance. A wrong id raises
        `LLMTerminalError`, which `mapping` treats as terminal on the FIRST call, and the
        message names both the configured id and what the server offers. Run lazily, not in
        `__init__`: constructing a provider must stay offline (the dashboard and the factory
        build one without running anything, and a constructor that raises makes the
        orchestrator fall back to the mock grader — a worse outcome than a loud stop).
        """
        if self._preflight_done:
            if self._preflight_error:
                raise LLMTerminalError(self._preflight_error, kind="model",
                                       hint="set LOCAL_LLM_MODEL to one of the served ids")
            return
        with self._preflight_lock:
            if not self._preflight_done:
                for client in self._clients:
                    served = self._served_ids(client)
                    if served is not None and self.model_version not in served:
                        self._preflight_error = (
                            f"local LLM node {self._url_of.get(id(client), '?')} does not serve the "
                            f"configured model '{self.model_version}' "
                            f"(LOCAL_LLM_MODEL); it serves: {', '.join(served)}")
                        break
                self._preflight_done = True
        if self._preflight_error:
            raise LLMTerminalError(self._preflight_error, kind="model",
                                   hint="set LOCAL_LLM_MODEL to one of the served ids")

    def _reset_rotation(self) -> None:
        """(Re)build the rotation over the currently healthy clients."""
        # itertools.cycle is not thread-safe on its own; grading calls it from
        # `mapping_concurrency` threads at once, and an unsynchronised counter hands one node
        # two calls while another sits idle.
        self._healthy = list(self._clients)
        self._benched.clear()
        self._cycle = itertools.cycle(self._healthy)

    def _next_client(self):
        with self._lock:
            self._release_expired()
            return next(self._cycle)

    def _quarantine(self, client) -> None:
        """Bench a node that failed — for a while, not for ever.

        Why bench it at all: measured 2026-09-07 on the twelve-node cluster, ten answered a
        grading call in 13-18s, one took 120s and one raised BadRequestError in 1s. Left in the
        rotation those two collect a twelfth of the run each, which is how a twelve-node pool
        finished slower than a single healthy node.

        Why RELEASE it again, added 2026-09-12: until now there was no release. `_healthy` only
        ever shrank, `_reset_rotation` ran once in `__init__`, and the provider outlives every
        run in a long-lived server process — the deployed container had been up two days. So a
        node that dropped ONE connection was gone until the container was rebuilt, and the pool
        ratcheted downwards across unrelated runs until the `len(self._healthy) > 1` guard was
        all that stopped it reaching zero. A pool of one serialises everything: measured the
        same day, a single grading call takes 216s on one node while twenty-six concurrent ones
        finish in 154s, so the difference between a full pool and a collapsed one is the
        difference between minutes and hours.

        The cooldown has to be long enough that a genuinely dead node is not retried on every
        call, and short enough that a blip heals inside one run. A grading call on this cluster
        takes ~100-220s, so five minutes is roughly one to three calls' worth of rest.
        """
        with self._lock:
            if client in self._healthy and len(self._healthy) > 1:
                self._healthy.remove(client)
                self._benched[id(client)] = (client, time.monotonic())
                self._cycle = itertools.cycle(self._healthy)

    def _release_expired(self) -> None:
        """Return benched nodes whose cooldown has passed. Caller holds `self._lock`."""
        if not self._benched:
            return
        now = time.monotonic()
        due = [k for k, (_c, t) in self._benched.items()
               if now - t >= QUARANTINE_SECONDS]
        for k in due:
            client, _t = self._benched.pop(k)
            if client not in self._healthy:
                self._healthy.append(client)
        if due:
            self._cycle = itertools.cycle(self._healthy)

    def suggested_concurrency(self) -> int:
        """`local_llm_calls_per_node` x the number of nodes — measured, not assumed.

        Measured 2026-09-12 against the thirteen-node Qwen3.5-4B cluster, sending the REAL
        grading prompt (10,102-char system + provision, ~2,900 tokens) and counting completed
        calls per minute:

            threads  per node   throughput    failed    median latency
                  1       0.1    0.3/min        0 %          216 s
                 13       1.0    2.6/min      7.7 %          189 s
                 26       2.0    9.4/min      7.7 %          104 s
                 39       3.0   12.3/min      7.7 %           98 s
                 52       4.0   16.7/min       23 %           94 s
                 78       6.0   19.4/min       18 %           74 s
                104       8.0   24.0/min       23 %           94 s

        Two things in that table decide the number. Throughput keeps climbing past 39 — this is
        not a plateau — but the FAILURE RATE stops being flat: 7.7 % at every level up to 39,
        then 18-23 % from 52. The kind of failure changes with it. Up to 39 the only error is
        URLError at a steady ~1 in 13, which is a constant per-call rate and not load; from 52
        the server starts returning HTTPError, which is the cluster saying it has had enough.

        A failed grading call is not free here. `mapping` counts it, skips that provision, and
        `_quarantine` benches the node that raised — so buying 40 % more throughput at three
        times the failure rate buys lost evidence and a shrinking pool. 39 is the last point
        where the cluster is being worked hard and still answering reliably.

        A BATCHING SERVER IS A THIRD SHAPE, and the failure rate cannot find its knee.
        Measured 2026-09-14 against the 4x V100 host (`leader`, vLLM 1.2.2 TP4 serving
        Qwen3.6-35B-A3B, `--max-num-seqs 64 --max-num-batched-tokens 8192`), real grading
        prompts, 144 DISTINCT ones per level (`tools/sweep_local_concurrency.py`):

            threads   throughput    failed   p50 latency
                  8     149/min       0 %        3.1 s
                 16     236/min       0 %        4.0 s
                 32     316/min       0 %        5.9 s      <- knee
                 48     307/min       0 %        9.4 s

        vLLM never refuses: past the knee it QUEUES, so 48 threads cost 60 % more latency for
        no throughput. On the CPU cluster the ERROR RATE marks the ceiling; here errors stay at
        0 % the whole way and the only sign of overshoot is throughput flattening while latency
        climbs. So read throughput, not errors, when re-measuring one of these.

        THE KNEE IS NOT `max_num_seqs` — it is 32 against a configured 64 — and WHY is not
        established. This paragraph first asserted `max_num_batched_tokens` (8192 against a
        ~3,900-token prompt, so ~2 prompts prefill per scheduler step). Splitting the call
        afterwards refuted that as the main cost (2026-09-15, `tools/`-driven, nonce per
        request so the prefix cache cannot serve it):

            prefill, ~3,900 tokens, uncached    0.76 s   (~5,100 tok/s — healthy)
            decode, per output token              10 ms  (104.6 tok/s single stream)
            a real 152-token answer             2.22 s   = 0.76 prefill + 1.45 decode

        DECODE IS TWO THIRDS OF A CALL, so prefill scheduling cannot be the whole story and
        raising `max_num_batched_tokens` is not the lever it was billed as. Two candidates
        remain untested: decode saturation on sm_70 (no INT4 tensor-core path, so AWQ weights
        dequantise to FP16 every forward pass), and MoE expert routing — 32 concurrent streams
        buy roughly 12x throughput rather than 32x, and a batch that routes to many different
        experts touches far more than the 3B "active" parameters, so it gets little of the
        weight-read amortisation a dense model would. Distinguishing them needs a dense model
        of similar quality benchmarked on the same box. Until then the number stands on the
        throughput curve above, which is measurement, and not on the explanation.

        The practical consequence is that OUTPUT LENGTH, not prompt length, is the per-call
        lever: every token the grader writes costs 10 ms, and 152 of them cost 1.45 s.

        MEASURE WITH DISTINCT PROMPTS OR THE NUMBER IS FICTION. An earlier sweep sent one
        identical request per level and reported 429/min at 64 threads, and a real run then
        managed 125/min at that setting. vLLM's prefix cache (77.7 % hit rate on this server)
        was serving the whole repeated prompt, so the sweep timed a cache rather than the
        model. The shared SYSTEM prefix is 64 % of this prompt by design, which is exactly why
        the error was so large.

        Bounded below by `settings.mapping_concurrency` so a single-node Ollama on a laptop
        does not end up with LESS concurrency than the shared default.

        SUPERSEDED where the server answers for itself, 2026-09-17. The table above counts
        NODES, which was the right unit for thirteen interchangeable boxes but says nothing
        about how many requests any one of them will run at once. llama.cpp publishes that as
        `total_slots` on `/props`, and a server started without `--parallel` reports 1: it
        queues everything else, so threads past the first buy nothing at all. Measured from the
        deploy host against the two surviving servers, eight real grading calls each:

            node              1 thread   2 threads   4 threads   8 threads
            Qwen3.5-4B          28.5s       31.0s       30.9s       29.0s   per call
            Qwen3.6-35B-A3B     15.0s       15.7s       17.5s       15.6s   per call

        Flat, both of them, because both report `total_slots = 1`. Sixteen threads at a
        one-slot server is not concurrency, it is a queue with a longer name. Asking the server
        makes the number honest, and makes it FOLLOW: raise `--parallel` on the server and the
        run picks the capacity up by itself, with nothing to re-tune here.
        """
        from ..config import settings                              # noqa: PLC0415
        per_node = max(1, int(settings.local_llm_calls_per_node))
        fallback = max(int(settings.mapping_concurrency), per_node * len(self._clients))

        slots = self.pool_slots()
        if not slots or any(s is None for s in slots.values()):
            # Ollama, vLLM and LocalAI do not publish `/props`; an unreachable node does not
            # either. Either way we have not been told, so nothing is assumed.
            return fallback
        # Never below 2: a pool that drops to one thread cannot overlap anything at all.
        return max(2, sum(slots.values()))

    def pool_slots(self) -> dict[str, int | None]:
        """Per node, how many calls to keep in flight there — None when the node does not say.

        Probed once per process and cached: the answer changes only when someone restarts the
        server, and `mapping` asks for it on every run.
        """
        with self._lock:
            if self._slots is not None:
                return self._slots
        probed = {u: _probe_concurrency(u) for u in self._url_of.values()}
        with self._lock:
            self._slots = probed
        return probed

    def pool_report(self) -> str:
        """One line naming what the pool actually is, for the run log.

        The pool had no voice: twelve of the thirteen addresses on the deploy host had left the
        tailnet and the only symptom was that grading took hours. A run should be able to say
        how many nodes answered and how much parallelism they offer, because "slow" and "gone"
        look identical from the outside.
        """
        slots = self.pool_slots()
        live = {u: s for u, s in slots.items() if s is not None}
        total = sum(live.values()) if live else 0
        parts = [f"{len(live)}/{len(slots)} node(s) answered"]
        if live:
            parts.append(f"{total} parallel call(s)")
        dead = [u for u, s in slots.items() if s is None]
        if dead and live:
            parts.append(f"unreachable or not llama.cpp: {', '.join(dead)}")
        return f"[llm] pool {self.model_version}: " + "; ".join(parts)

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        # Many local models don't honour response_format=json_object, so we instruct
        # firmly and rely on the robust parser in LLMProvider._parse_json.
        self._preflight()
        sys_msg = system + "\nReturn ONLY a valid JSON object, no prose, no code fences."
        cap = int(settings.local_llm_max_tokens)
        last: Exception | None = None
        for _ in range(max(1, len(self._healthy))):
            client = self._next_client()
            try:
                resp = client.chat.completions.create(
                    model=self.model_version,
                    temperature=0,
                    messages=[
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": user},
                    ],
                    **({"max_tokens": cap} if cap > 0 else {}),
                )
            except Exception as exc:                              # noqa: BLE001
                last = exc
                self._quarantine(client)
                continue
            return self._parse_json(resp.choices[0].message.content or "{}")
        raise last if last else RuntimeError("no local LLM node answered")
