"""Central configuration. All env-driven, all with safe defaults.

Nothing here hardcodes a provider — see `providers/` factories which read these
values. Importing this module never raises, so the app boots even with no `.env`.
"""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    # env_file is ABSOLUTE, not ".env". A relative path is resolved against the CURRENT
    # WORKING DIRECTORY, so the file was found only when the process happened to start in the
    # repo root. Launch from anywhere else — `cd frontend && streamlit run app.py`, a systemd
    # unit, a scheduler, an IDE run-config — and pydantic-settings silently found no file:
    # llm_provider fell back to its "mock" default and openrouter_api_key to "". The run then
    # completed, with a lexical mock grader, and the only symptom was mappings that looked
    # like a bad key. Nothing raised. ROOT is derived from __file__, so it is the same path
    # whatever the cwd.
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # providers
    # Default OCR engine, changed from "markitdown" (2026-08-14). MarkItDown does not do
    # raster OCR at all — it re-reads a text layer — so on a genuinely scanned page it
    # returned little or nothing, and what it did return was MARKDOWN fed into a splitter
    # that only understands plain text. It also placed last on the 200-document
    # opendataloader benchmark (0.589 overall, 0.000 on headings) against pdf-inspector's
    # 0.875. Text-layer PDFs never reached it anyway: the pipeline tries pdfplumber first.
    # RapidOCR is real raster OCR, pip-only (no system binaries), Apache-2.0 code, and the
    # engine the bundled CER=1.11% measurement was made with. Still swappable via OCR_PROVIDER.
    ocr_provider: str = "rapidocr"
    llm_provider: str = "mock"

    # llm
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-4-8"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    # OpenRouter (paid models only). Key is read from env/.env/secrets — NEVER hardcode it
    # in committed code. Default is empty on purpose.
    openrouter_api_key: str = ""
    # Paid default; `:free` tier removed from failover (429s daily even on funded keys).
    # Chosen by measurement, not reputation — tools/bakeoff.py over the verified benchmark in
    # data/benchmarks/grader_bakeoff.json (58 cases, 16 hand-read positives, the production
    # prompt). Two independent runs, identical result:
    #   mistral-small-3.2-24b  F1 0.903  prec 0.933  rec 0.875  $0.304/1k   2.8s   <- default
    #   gpt-4o-mini            F1 0.812  prec 0.812  rec 0.812  $0.591/1k   2.2s
    #   gpt-oss-120b           F1 0.800  prec 0.857  rec 0.750  $0.256/1k  20.0s
    #   deepseek-v4-flash      F1 0.786  prec 0.917  rec 0.688  $0.303/1k  11.5s   <- was default
    # The change that matters is RECALL: 0.688 -> 0.875 at the same price and four times
    # faster. A miss is a row absent from the submission, which is the expensive direction.
    # mistral and gpt-oss reproduced their scores exactly across both runs; the other two moved
    # by ~0.05, so the ranking gap between second and fourth is inside the noise and only the
    # first place is a firm result.
    # SUPERSEDED 2026-09-26 by a bench on 28 REAL rows (16 panel answers, 12 wrong rows, read by
    # hand): deepseek-v4-flash with reasoning OFF scored 28/28 after the second-pass check at
    # $0.19/1k calls. The table above measured it with reasoning left on, which is what made it
    # slow and lossy. See OPENROUTER_REASONING below.
    openrouter_model: str = "deepseek/deepseek-v4-flash"

    # ── the two declared engines (C4b, re-tested live as C5b) ─────────────────────────
    # Declared in Section 5 of the 30 September submission and frozen from that moment. They
    # live here rather than only in the README so the live-test screen, the run record and the
    # documentation cannot disagree about what was declared — and so a reviewer can see the
    # declaration in the configuration the tool actually reads.
    # At least one must be OPEN WEIGHT. Chosen 2026-09-27:
    #   A  deepseek-v4-flash — open weight, the production grader, $0.047/$0.094 per M tokens.
    #   B  gemini-3.7-flash — closed, 87.26% on Vals AI LegalBench (4th of 147 models, 22 Sep
    #      2026) and the cheapest model in its top ten at $0.75/$3.75 per M tokens; 28/28 on our
    #      28-row bench before any check. Reasoning cannot be switched off for it (see
    #      llm_openrouter._REASONING_MANDATORY). Roughly 30x the per-call cost of engine A.
    declared_engine_a_provider: str = "openrouter"
    declared_engine_a_model: str = "deepseek/deepseek-v4-flash"         # open weights
    declared_engine_b_provider: str = "openrouter"
    declared_engine_b_model: str = "google/gemini-3.7-flash"            # closed, hosted
    # Cap completion tokens. Two constraints pull in opposite directions:
    #   • a cap keeps OpenRouter's per-request credit pre-authorisation small — with NO cap,
    #     16-way concurrent calls can 402 (pre-auth exceeds balance) even on a funded key;
    #   • REASONING models (deepseek-v4-flash emits ~4-5K thinking tokens before the JSON)
    #     spend the SAME budget on thinking. At the old 1024 cap the thinking alone hit the
    #     limit (finish_reason=length) on most calls → empty/truncated JSON → the mapping was
    #     silently lost. Confirmed live: 49Q/P6-I2 vanished from runs at ~2/3 frequency.
    # 8192 fits observed thinking + answer with ~1.7x headroom while still bounding pre-auth
    # (16 × 8192 tokens ≈ $0.02 at deepseek-v4-flash prices). complete_json also retries once
    # with 4× the cap if a response still comes back truncated/unparseable.
    openrouter_max_tokens: int = 8192
    # Reasoning ("thinking") for hybrid models on OpenRouter: "" leaves the model's default,
    # "off" disables it, "low"/"medium"/"high" set its effort. Billed as output tokens, so for a
    # reasoning model it is most of the cost of a grading call.
    # Default "off": deepseek-v4-flash with reasoning on scored 19-20/28 against 28/28 with it
    # off, at up to 198 s a call (2026-09-26). A model that cannot switch it off is retried
    # with its own default.
    openrouter_reasoning: str = "off"
    # Retries against the SAME model when it returns 429, before considering another one.
    # Five with jittered exponential backoff covers a burst from sixteen concurrent workers.
    # See llm_openrouter._is_rate_limited for why a rate limit must not trigger model failover.
    openrouter_rate_limit_retries: int = 5
    # Upper bound (seconds) of one backoff step. The 8 s default was tuned for deepseek's
    # burst limits; a busy free/stealth model can stay 429 for minutes, so raise it (env
    # OPENROUTER_BACKOFF_CAP) rather than letting the call fall through to failover.
    openrouter_backoff_cap: int = 8
    # OPENROUTER_FALLBACK_ENABLED. True: a model that fails is replaced, per call, by the next
    # one in the PAID pool (registry.OPENROUTER_PAID_MODELS). False: only the chosen model is
    # asked, and a failure is counted as a failed call. A `:free` model never falls back to a
    # paid one, whatever this says.
    openrouter_fallback_enabled: bool = True
    # ── which UPSTREAM provider serves the model, and why it is pinned ──
    #
    # OpenRouter is a router: one model id is served by a dozen different companies on
    # different hardware, quantisations and kernels. Measured 2026-08-27, eight identical
    # calls were answered by SIX different providers — and that is not a billing detail, it
    # decides the answer. On one borderline Mongolian provision, six unpinned calls returned
    # three different verdicts.
    #
    # temperature=0 does NOT fix this and never could: it makes sampling greedy, but the
    # logits it is greedy over come from whichever machine answered. Nor is it purely a
    # cross-provider effect — four of those calls were served by the SAME provider and still
    # split two-two, because continuous batching changes the numerics per request.
    #
    # So the provider is pinned, and pinned to one MEASURED to be reproducible rather than to
    # a preference. Same prompt, four calls each:
    #
    #   DeepInfra     4/4 identical      ~2.4 s     <- pinned
    #   SiliconFlow   3 verdicts         ~65 s
    #   Parasail      2 verdicts         ~12 s
    #   DigitalOcean  3 verdicts         ~37 s
    #   Alibaba       4 verdicts         ~13 s
    #   StreamLake    1 verdict, 3 errors ~21 s
    #
    # Re-measure with tools/probe_provider_determinism.py before changing this list; the
    # ranking is a property of their serving stacks and will drift.
    # EMPTY by default, and that is a deliberate reversal. Pinning does work — two pinned runs
    # returned the same eight rows where three unpinned runs returned eight, two and six — but
    # hard-coding one company as the answer is the wrong shape for this project: provider
    # swappability is a scored property, and a pin buys stability by removing the very
    # substitutability it is supposed to demonstrate. The panel above is the determinism
    # mechanism instead, and it is provider- and model-agnostic by construction.
    #
    # The pin stays available as a second lever for a submission run that must be bit-exact.
    # Set OPENROUTER_PROVIDER_ORDER=DeepInfra (measured reproducible, ~2.4 s) after re-checking
    # with tools/probe_provider_determinism.py — the ranking is a property of their serving
    # stacks and drifts.
    openrouter_provider_order: str = ""
    # Fallbacks OFF by default. Falling through to an unpinned provider would keep the run
    # alive at the cost of the property this setting exists for, silently. When every pinned
    # provider refuses, llm_openrouter retries once WITHOUT the pin and logs that the run is
    # no longer reproducible — degraded loudly rather than quietly.
    openrouter_allow_fallbacks: bool = False
    # Cross-model second opinion on borderline REJECTIONS. When the primary grader rejects a
    # provision while itself signalling legal closeness (it names a better_sibling, or scores
    # legal_match >= 0.3 despite rejecting), a DIFFERENT model re-grades the same prompt in a
    # fully independent call (no shared context — so no anchoring/bias, unlike re-asking the
    # same model). Disagreement goes to a third model; majority (2-1) decides. This targets the
    # measured run-to-run flip-flops (e.g. MHR s77/P6-I2 pre-fix: satisfied 1/3 attempts) at a
    # bounded extra cost instead of voting on every call. openrouter-only (needs a second model
    # behind one gateway); a failover that lands the "second" opinion on the primary model
    # voids that vote (independence guard).
    crosscheck_enabled: bool = True
    #: The panel is THREE DISTINCT OPEN-WEIGHT FAMILIES — DeepSeek (primary), Qwen, GPT-OSS.
    #: Distinct families matter more than size: two models that share a lineage share their
    #: blind spots, and a panel of clones is a panel of one. Open weight matters because the
    #: submission has to be reproducible by someone who does not hold our API keys, and a
    #: closed model can be retired or silently revised under its own name. Both previous
    #: members (gemini-2.5-flash, gpt-4o-mini) were closed.
    crosscheck_model: str = "qwen/qwen3-30b-a3b-instruct-2507"
    crosscheck_tiebreak_model: str = "openai/gpt-oss-120b"
    crosscheck_max_calls: int = 40           # per-run cap on extra opinion calls
    # Google Gemini (OpenAI-compatible endpoint). Key from env/.env/secrets — never commit.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    # Self-hosted / local LLM via any OpenAI-compatible endpoint (Ollama, vLLM, LM Studio,
    # llama.cpp, LocalAI…). Point LOCAL_LLM_BASE_URL at the server's /v1. Ollama default
    # below; for a lab box set e.g. LOCAL_LLM_BASE_URL=http://gpu-lab:11434/v1 in .env.
    # Ollama ignores the key, so it stays empty.
    # Defaults are a PLAIN LOCAL OLLAMA, deliberately: this repository is public and a judge
    # is expected to clone it and reach a working system in under thirty minutes. A default
    # pointing at our own machine is one they cannot reach and cannot diagnose, and a key
    # committed here would live in the public history for good.
    # Whatever server a given machine actually uses — ours included — is configured
    # per-machine in `.env`, which is gitignored, and is named nowhere in this repository:
    #   LOCAL_LLM_BASE_URL / LOCAL_LLM_MODEL / LOCAL_LLM_API_KEY
    # This comment used to name our own host and model. That is a fact about one deployment,
    # it went stale twice in a month, and reading it as documentation of the system is how a
    # dead model name ends up being quoted back as what the pipeline calls.
    local_llm_base_url: str = "http://localhost:11434/v1"
    local_llm_model: str = "llama3.1"
    local_llm_api_key: str = ""
    # A 4B server answering a 4,200-token grading prompt under concurrency runs past
    # 120s and every call over the line returns APITimeoutError, which reads as a
    # broken measurement rather than a slow one (2026-09-06: 78 of 90 replay rows).
    local_llm_timeout_seconds: float = 600.0
    # Longest answer asked for, in tokens (0 = no limit). A small model sometimes counts for ever
    # ({"1":…,"2":…, … "90":…) and then ends in a timeout that looks like a lost connection.
    # 99.9% of 58,000 stored verdicts are under 1,600 bytes; the rest is room for a "think" chain.
    local_llm_max_tokens: int = 8192
    # How long to wait for the TCP handshake, as opposed to the answer. These are different
    # questions and collapsing them into one number is expensive: a node that has left the
    # tailnet does not refuse the connection, it swallows the SYN, so the client waits out the
    # kernel's own retry ladder. Measured from the deploy host 2026-09-17 against three
    # addresses still listed in its pool: 133.3s, 135.2s, 135.2s to fail — each, and the pool
    # re-offers a benched node every QUARANTINE_SECONDS, so the toll recurs all run. A healthy
    # node on the same tailnet completes the handshake in about a second, relay included, so
    # five seconds is generous for a live node and cheap for a dead one. Reaching the server
    # is separately allowed to take `local_llm_timeout_seconds`; this bounds only reaching it.
    local_llm_connect_timeout_seconds: float = 5.0

    # azure ocr
    azure_vision_endpoint: str = ""
    azure_vision_key: str = ""

    # tesseract
    tesseract_cmd: str = ""
    poppler_path: str = ""

    # Vision-model OCR — the fallback for scripts no local recognition model covers
    # (Mongolian Cyrillic, Lao). OpenAI chat-completions
    # shape, so the same code reaches a hosted router or a local open-weights server: point
    # vlm_ocr_base_url at http://localhost:11434/v1 with an Ollama-served Qwen2.5-VL and the
    # pipeline uses no proprietary API at all, which is what the Section 3 declaration claims.
    vlm_ocr_base_url: str = "https://openrouter.ai/api/v1"
    vlm_ocr_api_key: str = ""
    # Chosen on MDPBench (3,400 real documents, 17 languages, digital and photographed), which
    # is the only public benchmark covering the scripts we actually need. Scores for this exact
    # model: 68.3 overall - Vietnamese 79.1, Indonesian 68.5, Thai 61.9, Russian 58.4,
    # Chinese 57.9.
    #
    # It replaces qwen/qwen2.5-vl-72b-instruct, which was picked on reputation: no benchmark
    # covers it, and it costs about four times as much per page ($2.50 against $0.64 per 1k).
    # Two things beyond the score decided it. The weights are Apache-2.0, so the same engine can
    # be self-hosted and the Section 3 "no proprietary API" declaration still holds. And 8B is
    # small enough that self-hosting is a real option rather than a formality.
    vlm_ocr_model: str = "qwen/qwen3-vl-8b-instruct"
    # Opt-in escalation for pages nothing else can read at all. The Gemini 3 Pro family tops
    # MDPBench at 86.4 overall (Russian 90.4, Vietnamese 91.6, Thai 85.5) - about 18 points
    # above the default, at roughly 23x the price, and proprietary. Worth it only where the
    # alternative is no text; never a default, and never on the core path.
    vlm_ocr_model_high_accuracy: str = "google/gemini-3.1-pro-preview"
    # Off by default: it bills per page and returns no confidence to grade, so it must be an
    # explicit choice. `vlm_ocr_auto_fallback` lets it rescue ONLY the case where the
    # alternative is a hard failure — no installed engine has a model for the script.
    vlm_ocr_auto_fallback: bool = True

    # confidence routing
    conf_auto_accept: float = 0.85
    conf_review_floor: float = 0.60
    # Second-pass check of every ACCEPTED row by quotation (mapping.verify_mapping). Measured
    # 2026-09-26 on the 2026-09-25 rows of seven economies: it refused 50/164 SG, 101/291 AU and
    # 107/234 MY rows outside 7.1 — nearly all of them rows a reading had already judged wrong —
    # and kept every panel answer checked on all seven (one borderline MY CPC s116 aside). It
    # costs one call per accepted row, about a fifth of the grading calls. Off → the confidence
    # score goes back to not separating right rows from wrong ones.
    verify_enabled: bool = True
    # OpenRouter model for that check; empty = the grader's own model. The check is where a
    # stronger model pays: it runs only on ACCEPTED rows. Measured 2026-09-27 on 42 real accepted
    # rows (24 right, 18 wrong, x2): deepseek-v4-flash kept 46/48 right and refused 20/36 wrong
    # — it accepted "di luar wilayah Indonesia" (OUTSIDE Indonesia) as proof of in-country
    # storage; deepseek-v4-pro-0813 kept 48/48 and refused 31/36, about $0.15 more per economy.
    verify_model: str = "deepseek/deepseek-v4-pro-0813"

    # storage / outputs
    veritrade_db: str = "outputs/veritrade.db"
    output_dir: str = "outputs"
    # The laws that results cite, kept so a reviewer can check a quote on the original: the
    # folders `source_files/` (published PDFs and pages) and `source_texts/` (their extracted
    # text) under this directory. Empty = OUTPUT_DIR. Set it to a server share to keep other
    # machines light; `tools/source_store.py` copies the store there and verifies it by hash.
    source_store_dir: str = ""
    # After a live run, also keep the published page or PDF of cited laws that the portal gave us
    # as text (legalinfo.mn, law.go.th, India Code). A few requests per cited law.
    keep_originals: bool = True
    # Cloud-ready storage: everything goes through SQLAlchemy, so moving to a hosted
    # Postgres is a one-line change — set DATABASE_URL=postgresql+psycopg://user:pw@host/db
    # (and pip install psycopg[binary]). Empty → the local SQLite file above.
    database_url: str = ""

    # auth / sessions
    auth_enabled: bool = True
    # Days a "stay signed in" session cookie stays valid before re-login is required.
    session_days: int = 14
    # Google sign-in is optional: it only appears when Streamlit's OIDC block is
    # configured in .streamlit/secrets.toml (see docs/AUTH.md). Email+password always works.
    google_auth_enabled: bool = True

    # crawl / fetch (Zone 1 live discovery)
    # A browser-like UA gets past the basic bot blocks some gov portals apply (SG SSO
    # returns 403 to unknown agents); override in .env to identify your crawler instead.
    crawl_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 VeriTrade-Research/0.2"
    )
    crawl_accept_language: str = "en,ms;q=0.8"
    # Polite gap between requests to the SAME host. 1.0 = the organisers' own ceiling (README
    # template: 1 request per second per host). Was 2.0; measured 2026-09-30 on the four
    # longest single-host lanes (AU, MN, RU, TH, both pillars): identical document lists, no
    # extra non-200 answer, 5-45 s saved per pass. A robots.txt Crawl-delay still wins when
    # larger, and `crawl_delay_floor_by_host` keeps hosts with a known slow-down response slower.
    crawl_delay_seconds: float = 1.0
    # sso.agc.gov.sg answers pressure with EMPTY browse windows rather than an error (see
    # adapter_singapore) — a silent loss of Acts — and 1.0 s was not measured there. Kept at 2.
    crawl_delay_floor_by_host: dict = {"sso.agc.gov.sg": 2.0}
    # Hosts whose bot check the stealth browser passes once, up front, and for how many seconds
    # the token it is given is used before a new one is fetched (pipeline/clearance.py). AWS WAF's
    # own default is to honour a token for 300 s; 240 renews before the portal has to ask.
    # {} = never; FETCH_BROWSER_ON_BLOCK=false switches it off too.
    crawl_clearance_hosts: dict = {"sso.agc.gov.sg": 240.0}
    # robots.txt is enforced, not merely read for its Sitemap line (pipeline/robots.py). ON by
    # default because a ministry running this tool should not have to configure politeness, and
    # because five tools read the same portals within the same hour on 15 October. Turning it
    # off is a deliberate act that names itself in the run log.
    crawl_respect_robots: bool = True
    # Reuse a cached body younger than this without any network round-trip (0 = always
    # revalidate). Scrapling has no conditional GET, so without a TTL every run re-downloads
    # every PDF in full — ~10 min of fetch on the slow MY portal.
    fetch_ttl_hours: float = 24.0
    # Full-result cache: a repeat run with identical inputs AND identical code returns the stored
    # result instantly, marked on screen with the date it was made. Three things end a stored
    # result: a code change (the key carries a fingerprint of backend/ + sources.yaml, and older
    # files are deleted on the next write), a newer live run of the same configuration (same key,
    # so it overwrites), and this TTL. It was 0 (= never expire) until 2026-09-29, which let
    # results from before a fix outlive the fix; the fingerprint now covers that, so the TTL
    # only bounds how old a portal crawl can be — 30 days. 0 still means "never expire".
    result_cache_enabled: bool = True
    result_cache_ttl_hours: float = 720.0
    crawl_timeout_seconds: float = 30.0
    # The dashboard may start due checks of the law library (`corpus/refresh.py`). It starts none
    # until an administrator turns the schedule on; false removes the thread as well.
    library_scheduler: bool = True
    # Zone-1 fetch engine: scrapling (default) | httpx | auto.
    #   scrapling = Scrapling primary (real-browser TLS impersonation — the more reliable
    #               crawler against bot-protected portals), httpx fallback
    #   httpx     = httpx primary, Scrapling escalation only when httpx is blocked
    #   auto      = Scrapling if installed, else httpx
    crawl_fetcher: str = "scrapling"
    # crawl_browser=true also allows Scrapling's stealth (Camoufox) browser for JS-gated
    # portals — needs `scrapling install` to download the browser first.
    # Escalate to the stealth browser when a portal REFUSES the fetch (403/429), even with
    # crawl_browser off. A refusal is the one failure a browser can overturn, and the cost is
    # paid only on documents that would otherwise be lost outright: measured 2026-08-30,
    # peraturan.bpk.go.id refused httpx and Scrapling and served the browser the same page in
    # full. Set false to keep a run strictly non-browser.
    fetch_browser_on_block: bool = True
    crawl_browser: bool = False
    cache_dir: str = "data/cache"              # downloaded law bodies live here (content-hashed)
    fetch_max_bytes: int = 60_000_000          # 60 MB hard cap per document
    # Extraction (OCR/PDF-to-text) is the single biggest per-run cost bucket (~44% of wall-clock,
    # ahead of embedding and LLM grading combined — profiled on a live AU crawl). The fetched BODY
    # is already content-addressed and cached; this caches the RESULT of running MarkItDown/OCR on
    # it too, keyed by (content hash, ocr provider), so re-processing an already-seen document
    # (same bytes, common across repeat/nearby-in-time live runs within fetch_ttl_hours) skips the
    # OCR/pdfplumber pass entirely instead of re-parsing every page from scratch.
    extraction_cache_enabled: bool = True
    # Grading verdicts, keyed on (model_version + SYSTEM + user prompt) — see
    # `pipeline/grade_cache.py`. Grading was the only expensive stage without a cache, and so
    # the only one that cost the same on every run: 151.4s of a 200s warm Singapore pillar-7
    # run, measured 2026-09-14. An engine swap MISSES by construction (model_version is in the
    # key), which is what keeps the panel's two-engine comparison honest.
    #
    # OFF BY DEFAULT (2026-09-30, at the code freeze), for two things it does not yet handle:
    #   * it has no expiry and is read even on a FRESH run — "Search again", `--fresh`, and every
    #     live-test pass — which the README promises "grades afresh". On 15 October a rehearsal
    #     of the same task on the same machine would make engine A report near-zero time and
    #     cost for the live hour;
    #   * its hit count is not surfaced in the run log or the cost table, so a cache-served run
    #     looks like a fast live one.
    # Turn it on (GRADING_CACHE_ENABLED=true) for development re-runs; it is exact there.
    grading_cache_enabled: bool = False
    # Documents are extracted independently of each other — run them concurrently (was strictly
    # sequential) so wall-clock scales with the SLOWEST single document, not the sum of all of
    # them. I/O-bound (pdfplumber/MarkItDown release the GIL during parsing), so a thread pool is
    # enough; no process-pool complexity needed.
    #
    # DO NOT RAISE THIS TO THE CORE COUNT. The binding constraint is MEMORY, not CPU: an attempt
    # to measure 16 workers on this 16 GB / 12-core box was killed by the OOM reaper
    # (2026-09-14, `tools/bench_extraction_concurrency.py`), even though the largest cached
    # document is 4 MB — MarkItDown/pdfplumber expand a PDF by orders of magnitude while parsing
    # it, and the peak is per WORKER. Extraction is the largest cold-run stage (617s of a live
    # SG pillar-7 run), so raising this is a standing temptation; the cost of getting it wrong
    # is the whole run dying rather than running slowly. Measure peak RSS per worker on the
    # target machine before changing it.
    extraction_concurrency: int = 8
    # Candidate cap per (economy, pillar). MEASURED against the panel's own SG pillar-7 rows,
    # counting how many of the twelve laws they cite reach the shortlist:
    #
    #     cap 18 -> 6/12   (no Employment Act 1968, no Telecommunications Act 1999)
    #     cap 22 -> 8/12
    #     cap 26 -> 8/12
    #     cap 30 -> 8/12
    #
    # 22 is where the curve flattens, and it flattens because the four still missing are PDPC
    # guidance notes and an IMDA licence condition that are not published on sso.agc.gov.sg at
    # all — a catalogue gap, not a ranking one, and no cap reaches them.
    #
    # The old note said "18 covers all SCORED SG P6/P7 answers". That was true of a P6+P7 run,
    # where discovery runs ONCE PER PILLAR and the pillar-6 lane happened to carry the Companies
    # Act in on its own budget. A pillar-7-only run — which is what the judges may ask for — got
    # 18 documents total and left it out.
    #
    # Cost of the change is fetch and extraction, not grading: mapping is bounded by the
    # retrieval shortlist (`retrieve_max_top_k`) per indicator, not by corpus size.
    discovery_max_docs: int = 22
    # A run over pillars 6 AND 7 calls discovery once per pillar, and the portal-ENUMERATING
    # lanes (tl_gazette, la_gazette, sg_sso) read the SAME query-independent index pages both
    # times: Timor-Leste's 18 pages sit behind the portal's own Crawl-delay: 10, so pillar 7
    # re-paid ~185 s for bytes it had read a minute earlier. Those pages are kept in memory for
    # this many seconds and served from there (no request, no politeness pause). 0 turns it off.
    # Per process, never on disk: a run in the same server process within this window reuses
    # them too, so it is kept short -- a statute index does not change in fifteen minutes.
    discovery_page_memo_seconds: float = 900.0
    # ── the unit of one discovery pass (backend/pipeline/discovery_unit.py) ──
    # "pillar": one pass per pillar, its indicators sharing the words and the document places.
    # "indicator": one pass per indicator, with its own words and its own places, so none takes
    # another's; a page is asked for once per run and reused. NOT MEASURED: the default stays
    # "pillar" until it has been.
    discovery_unit: str = "pillar"
    # Documents one indicator may bring in "indicator" mode. 0 = a quarter of what a whole pillar
    # gets in that economy (its base places plus every lane's `adds_docs`), at least 12. A
    # quarter, because pillars 6 and 7 hold four and five indicators: nine passes then bring
    # about as many documents as the two pillar passes. A fixed figure cannot do that, because
    # a pillar gets 22 places in Mongolia and 224 in China.
    discovery_indicator_docs: int = 0
    # The principal law of each KIND an indicator needs (companies, customs, criminal, labour …)
    # is looked up by name in the portal's list and added to what the search kept
    # (backend/rdtii/law_kinds.py, backend/pipeline/law_kinds.py).
    # "other": runs with none of pillars 6 and 7; "all": every run; "off".
    discovery_law_kinds: str = "other"
    # ── per-indicator discovery (backend/pipeline/per_indicator.py) ──
    # The search unit is the INDICATOR, not the pillar: a source with `queries_by_indicator:`
    # in data/sources.yaml has its terms interleaved round-robin across the run's indicators
    # (every indicator's 1st term before any indicator's 2nd), every document records which
    # term(s)/indicator(s) found it, and the budget cut keeps a floor per indicator.
    # OFF restores the pillar-keyed behaviour exactly (legacy `queries_p<N>` lists, each
    # adapter's legacy term caps, plain score cut) -- the ablation switch the paper reports.
    discovery_per_indicator: bool = True
    # Native-language words for pillars 1-5 and 8-12 (`rdtii/query_terms_wide_i18n.py`), in portal
    # search, title ranking and retrieval. Pillars 6 and 7 do not read them. False = those runs
    # search in English and rank titles as before 2026-12-30.
    native_terms_other_pillars: bool = True
    # Optional cap on terms PER INDICATOR (0 = none, the default). Exists only so a portal with
    # a hostile WAF can be throttled; a source can also set `max_terms_per_indicator:`.
    discovery_terms_per_indicator_cap: int = 0
    # When the document budget cuts, every indicator that found anything keeps at least this
    # many of its best documents (a document serving several indicators counts once). 0 = off.
    discovery_indicator_floor: int = 2
    # A lane with `adds_docs:` (China's gazette, the regulator listings) fills only ITS OWN
    # slots, and the base budget is cut among the other lanes, instead of one score cut over
    # every lane. False = the shared cut. Inert with DISCOVERY_PER_INDICATOR=false.
    discovery_lane_quotas: bool = True
    # Slots such a lane could not fill go to the base budget. False = they stay unused.
    discovery_lane_quota_spill: bool = False
    # A source may set the base budget of its economy (`base_docs:`), where one portal holds every
    # family of instrument and 22 places are few for them. False = discovery_max_docs everywhere.
    discovery_source_base_docs: bool = True
    # ── regulator-listing lanes (backend/pipeline/adapter_regulator_listing.py) ──
    # One switch for the whole family: `regulator_listing` (a regulator's own publication
    # listing, screened by full text) and `in_subordinate` (Rules/Regulations India Code files
    # under an Act the statute lane found) and `au_instruments` (regulations and rules on
    # Australia's register). OFF = those sources are skipped and return nothing,
    # so the run is the statute-only run -- the ablation the discovery measurement reports.
    discovery_regulator_lanes: bool = True
    # ── search DEPTH on a per-indicator source (each its own ablation switch) ──
    # All three act ONLY where per-indicator discovery is active for the source (switch on AND
    # `queries_by_indicator:` present), so DISCOVERY_PER_INDICATOR=false stays the legacy run.
    # Pagination: walk result pages 2..N of a term, N = the source's `search_depth: pages:`
    # (Indonesia's id_bpk). False = page 1 only, as before.
    discovery_search_depth: bool = True
    # Instrument-type passes: re-run a source's topic terms restricted to the portal's OWN
    # instrument-type filter (`type_passes:` — id_bpk's `jenis`), so regulator rules are not
    # buried under statutes with similar titles. False = no type passes.
    discovery_type_passes: bool = True
    # Relevance weights by instrument type from the source's `type_weights:` instead of the
    # adapter's built-in table (id_bpk). False = the adapter's legacy table.
    discovery_type_weights: bool = True
    # China: a cac.gov.cn "notice of issuance" (关于印发《X》的通知) row is re-titled to the
    # instrument it issues (X) instead of being dropped as a report ABOUT X. False = dropped,
    # as before. Acts only with per-indicator discovery active for the source.
    discovery_cn_issuance_notices: bool = True
    # China: the instruments cac.gov.cn's search returns are ranked by their full text instead of
    # their title alone (`adapter_china._screen_full_text`; the source's `max_screen:`).
    discovery_cn_full_text_screen: bool = True
    # China: the State Council policy library and the NPC's list of enacted texts, walked page by
    # page and screened by full text (`adapter_cn_listing`). False = neither is asked.
    discovery_cn_listings: bool = True
    # India Code: ask for Central sections only, and for a conjunction within one sentence
    # before anywhere in the section (`adapter_india.query_forms`). OFF: measured 2026-12-22 it
    # found as many reference laws as the phrases sent as written (one gained, one lost on
    # pillar 6) for 12 more requests, and the Acts kept were no more relevant.
    # Acts only with per-indicator discovery active.
    discovery_in_query_forms: bool = False

    # ── working translation of the evidence (backend/pipeline/translate.py) ──
    # On by default because the run it exists for — a non-English economy — is otherwise
    # unverifiable by the people producing it, and because it costs NOTHING on an economy
    # already in the target language: those are skipped without a call. Distinct law names are
    # translated once each and every result is disk-cached by source text, so a re-run of the
    # same economy spends nothing either.
    translation_enabled: bool = True
    #: The language the reviewer reads. English by default — it is what the panel reads and
    #: what the mapping rationale is already written in — but set TRANSLATION_TARGET_LANG to
    #: any language for an internal review pass.
    translation_target_lang: str = "English"
    #: Input cap per call. A snippet longer than this is a whole article the reviewer will
    #: open the source URL for; the cell is marked truncated rather than silently cut.
    translation_max_chars: int = 6000
    discovery_max_pages: int = 1               # search-result pages to walk per query
    # Web-search discovery breadth. Results are collected ROUND-ROBIN across queries — each
    # query's top hit before any query's 2nd — so a specific law-type query ("companies act")
    # is never crowded out by abundant data-protection results. per_query caps results pulled
    # from each query; max_queries caps how many of the (deduped) keyword queries we fire (one
    # search engine call each). Set to cover a full single-pillar keyword list (~90) so no
    # indicator's queries are structurally truncated — esp. P7-I5 government-access law types.
    # Safe on a rate-limited free engine: websearch's circuit breaker stops firing once the
    # engine blocks (so a high cap never hangs), and a Serper key fires them all reliably.
    discovery_per_query: int = 4
    discovery_max_queries: int = 90
    # Connect (not read) timeout for the web-search engines -- see websearch.search.
    websearch_connect_timeout_seconds: float = 8.0

    # retrieval (Zone 1 ranking)
    dense_retrieval: str = "auto"              # auto | on | off — 'auto' = dense if installed
    embed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    # Persist provision embeddings to disk (text-hash + model key) — re-runs and the second
    # pillar skip re-encoding (~250s saved); vectors are byte-identical so rankings don't change.
    embed_cache_enabled: bool = True
    # Opt-in speed knob: skip embedding provisions with no concept vocab AND no BM25 signal.
    # ~75% embed saving, but full-pipeline A/B showed it changes a handful of final rows
    # (shortlist cut-line shifts) — default OFF; enable for fast non-submission runs only.
    dense_concept_gate: bool = False
    # final = alpha*bm25 + (1-alpha)*dense. 0.65 was MEASURED, not guessed: on the 382-law
    # evaluation corpus scored against the RDTII Round-1 Database, alpha 0.65 retrieves every
    # provision the panel cited (18/18) where 0.50 gets 17/18, and both ends of the range are
    # clearly worse (pure dense 16/18, pure BM25 16/18). See tools/sweep_retrieval.py.
    hybrid_alpha: float = 0.65
    cross_encoder: str = "auto"                # auto | on | off — cross-encoder rerank
    cross_encoder_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    # ms-marco is English-ONLY. Scoring a Chinese or Mongolian provision with it does not
    # return a weak signal, it returns noise — and that noise is fused into the final ranking
    # with the same weight as BM25 and the embeddings. For a non-Latin economy we load this
    # multilingual reranker instead, and if it is unavailable we run with NO cross-encoder:
    # two good signals beat three when the third is arbitrary.
    cross_encoder_model_multilingual: str = "BAAI/bge-reranker-v2-m3"
    # …and it is OFF by default, because it is 25x slower and that is not a trade, it is a wall.
    # Measured on this machine: ms-marco-MiniLM-L-6-v2 scores 245 pairs/s, bge-reranker-v2-m3
    # scores 9.9 (568M parameters against 22M). The first full China run spent 40,462 seconds —
    # eleven hours — inside retrieval for 268 provisions, where Singapore spent 100 seconds for
    # 3,218. The live test allows sixty minutes total. So a non-Latin economy runs on BM25 +
    # dense embeddings unless someone turns this on deliberately, with a GPU or time to spare.
    cross_encoder_multilingual_enabled: bool = False
    rrf_k: int = 60                            # Reciprocal-Rank-Fusion constant
    # Cross-encoder cost controls. It is the slowest stage by an order of magnitude — 21
    # pairs/s on this CPU against ~45 embeddings/s — so these decide whether a precompute pass
    # takes an afternoon or a week.
    #   pool_mult  how many candidates get cross-encoded, as a multiple of the shortlist size.
    #              MEASURED both ways, and left at 3:
    #                • WIDENING is actively harmful. Scoring 400 / 1,350 / 4,000 / 12,000 / ALL
    #                  provisions changed statute recall by NOTHING (33/47 at every size) while
    #                  the median rank of a correct target fell from 241 to 477 — a bigger pool
    #                  mostly lifts noise above the answer. Cross-encoding the whole corpus
    #                  would have cost ~33 h to rank WORSE.
    #                • NARROWING to 1 scored identically end-to-end (law 23/23, provision
    #                  18/19) for a third of the work — but in the shipped configuration the
    #                  whole cross-encoder stage is only ~29 min for all three economies, so
    #                  that saves ~20 min of an ~8 h precompute. Not worth giving up the
    #                  headroom to promote a candidate from outside the top-K on economies we
    #                  have not measured. Revisit if a Finals corpus makes the stage expensive.
    #   batch_size 64 measured 1.22x faster than the library default of 32 on real provisions
    #              (pairs are ~300 tokens, so the default leaves the CPU underfed).
    #   cache      scores are deterministic in (model, query, provision text), and this was the
    #              only layer without a cache, so every experiment re-scored unchanged pairs.
    cross_encoder_pool_mult: int = 3
    cross_encoder_batch_size: int = 64
    cross_encoder_cache_enabled: bool = True

    # Zone-2 coverage: when a run has <= grade_all_max_provisions provisions, EVERY provision
    # is graded against EVERY indicator (no top-k cap) so nothing relevant is missed — the
    # rubric rewards coverage. Above that (full Acts at live-crawl scale) we fall back to a
    # retrieval shortlist whose size scales with the corpus (retrieve_fraction of provisions,
    # at least retrieve_top_k). A provision may map to several indicators either way.
    grade_all_max_provisions: int = 80
    # Large-corpus shortlist: how many top-ranked provisions per indicator go to the LLM. The
    # hybrid retriever (BM25 + dense + cross-encoder rerank) puts the relevant provisions in
    # the top handful (verified: AU Privacy Act APP 8 ranks #1 for P6-I4 out of 700+), so a
    # small recall-safe shortlist captures them — grading 30% of 1200 provisions (the old
    # default) was ~1400 LLM calls for no recall gain. Shortlist = clamp(corpus*fraction,
    # retrieve_top_k floor, retrieve_max_top_k cap); the cap bounds latency + cost.
    # Shortlist size per indicator. RE-DERIVED FROM MEASUREMENT (see docs/retrieval-redesign.md):
    # on a 382-law corpus (36k provisions) scored against the judges' own Database, provision
    # recall is 0.833 at the old cap of 40, 0.944 at 150 and 1.000 at 300 — and FLAT from 300
    # to 1200, so 300 is the knee, not an arbitrary ceiling. Cost does not grow with the corpus:
    # the cap binds, so a 500k-provision national corpus still grades 300/indicator.
    retrieve_top_k: int = 40                    # floor — always grade at least this many/indicator
    retrieve_fraction: float = 0.05             # scale gently with corpus size
    # 450 (was 300) — RE-MEASURED 2026-08-19 against the panel's own evidence, per piece of
    # evidence rather than per indicator. The knee is sharp and sits exactly here: K=330/360/
    # 400/425 recover nothing over 300, K=450 recovers two more cited provisions, and 475/500
    # add nothing further. Indicator-level recall improves with it (law 22/23 -> 23/23,
    # provision 17/19 -> 18/19), and grading a 300-candidate sample of everything K=450 ADDS
    # over K=300 produced ZERO accepted mappings, so the extra budget costs money and not
    # precision. Every cleverer mechanism tried was dominated — see docs/retrieval-depth-proposal.md.
    retrieve_max_top_k: int = 450               # GLOBAL top-k/indicator (latency + cost ceiling)
    # Per-law reservation: give each law its own top-N slots before the global budget is spent.
    # MEASURED OFF (see docs/retrieval-redesign.md). Two independent problems:
    #   • at k=3 the reservation pass alone wants one slot per law, which on a multi-hundred-law
    #     corpus exceeds the whole budget — the shortlist degenerates into "one provision from
    #     each of the top-k laws", maximum breadth and zero depth, and provision recall falls;
    #   • the reservation ranks provisions WITHIN each law (BM25 is renormalised per law), so a
    #     mediocre provision from an off-topic Act outranks a strong one from the right Act.
    # End-to-end on the shipped code: per_law_k=0 -> 17/18 cited provisions retrieved, per_law_k=1
    # -> 16/18, with worse shortlist purity at 1 (density 0.133 vs 0.191 on AU). The guarantee
    # only pays if it is re-implemented against GLOBAL scores; until then, off.
    retrieve_per_law_k: int = 0
    # Semantic-recall floor: also pull the strongest pure bi-encoder (dense) matches into the
    # shortlist even when the cross-encoder demoted them — guards concept matches phrased in
    # unexpected words. Dense scores are mapped to [0,1]; ~0.55 is "clearly on-topic".
    dense_recall_floor: float = 0.55
    # How many such extra matches to admit. Was hardcoded to max(2, k//3). MEASURED INERT at
    # the current shortlist size: at k>=150 it changed provision recall by 0.000 while adding
    # ~10% more LLM calls — the budget already reaches deeper than the guarantee does. Default
    # 0; raise it if retrieve_max_top_k is ever lowered, where the guarantee earns its cost.
    dense_recall_extra: int = 0
    # Concurrent LLM grading calls, for a provider that cannot answer for itself. Fitted to
    # ONE CLOUD ENDPOINT: deepseek throughput plateaus ~12, so 16 is headroom without the
    # regression seen at 24+. That is a rate-limit ceiling, and it is the wrong shape of number
    # for a self-hosted cluster, whose capacity is its node count and which has no rate limit
    # at all — 16 threads across thirteen nodes leaves most of them idle. `LocalLLM` overrides
    # this with its own measured figure; see `LLMProvider.suggested_concurrency`.
    # Tune via MAPPING_CONCURRENCY.
    mapping_concurrency: int = 16
    # OpenRouter's own figure (`OpenRouterLLM.suggested_concurrency`), 2026-09-30. The
    # "plateau ~12" above was measured with reasoning ON, when a call ran for minutes; with it
    # off (the declared engine A) each call is ~5 s and the ceiling moved. Measured on the real
    # grading prompt + second-pass check, 160-192 calls a step: 16 workers 1.7-2.1 calls/s,
    # 48 → 3.2-4.4, 64 → 3.9-4.5, 96 → 2.9 with a connection error. No 429 and no failed call
    # at 48. The calls are identical, so the output is too — only the wall clock moves. Kept
    # separate from mapping_concurrency so providers nobody measured (and the self-hosted pool,
    # whose floor that setting is) keep 16. Tune via OPENROUTER_CONCURRENCY.
    openrouter_concurrency: int = 48
    # Grading calls to keep in flight PER NODE of a self-hosted pool. 3 is measured, not
    # assumed — the table is in `LocalLLM.suggested_concurrency`, and the short version is that
    # failures stay flat at 7.7% up to three per node and jump to 18-23% at four, where the
    # cluster starts returning HTTPError instead of answering. Tune via
    # LOCAL_LLM_CALLS_PER_NODE.
    local_llm_calls_per_node: int = 3
    # Grading calls to keep in flight at a vLLM node. vLLM batches continuously and will not
    # state a ceiling, so unlike llama.cpp's `total_slots` this cannot be read off the server —
    # it is measured. Against the team's own vLLM (Qwen3.6-35B-A3B-AWQ) with the run's real
    # 4,051-token prompt, 2026-09-18:
    #
    #     threads    2      4      8     16     32     64
    #     calls/s  0.80   1.33   2.36   4.02   5.03   4.09
    #
    # Throughput climbs to 32 and turns over by 64: past the peak the scheduler holds more
    # requests than it can keep resident and adds queueing time for nothing. Tune via
    # LOCAL_LLM_VLLM_CONCURRENCY.
    local_llm_vllm_concurrency: int = 32
    # The grading model reads every provision once, several to a call, and names the indicators
    # each may touch; those pairs are graded besides the ranked shortlist (pipeline/screen.py).
    screen_enabled: bool = True
    # After the quote check the grading model marks each accepted provision as core evidence or
    # extended reference, one call per law and indicator (pipeline/role_step.py). Off = all core.
    evidence_role_enabled: bool = True
    # Per-economy shortlist budget (data/retrieval_budget.json, generated by
    # tools/measure_budget.py). The numbers above are a SINGLE curve fitted to three economies
    # at once, and the per-economy split shows why that is a compromise: Singapore reaches
    # provision-recall 1.000 at k=40 while Australia needs 300. An economy with no measured
    # entry keeps the formula above unchanged, so switching this off can only ever cost money,
    # never coverage. Off → every economy uses the untuned default.
    retrieval_budget_enabled: bool = True
    # Circuit breaker for the grading loop. If this many calls have failed and NOT ONE has
    # succeeded, the run stops issuing calls: whatever is wrong is systemic (dead key, spend
    # cap, provider outage), not per-provision. Measured cost of not having it: a Singapore
    # pillar-6 run on an exhausted key made 968 calls, every one of them doomed, and reported
    # a spend cap as a bad key. A provider that classifies the failure as terminal
    # (LLMTerminalError) trips the breaker on the FIRST call, without waiting for this count.
    mapping_failure_breaker: int = 25

    # Zone-2 retriever: auto | hybrid | lightrag.
    #   hybrid   = built-in BM25+dense+cross-encoder (fast, always available, no LLM)
    #   lightrag = HKUDS LightRAG graph-RAG (semantic KG retrieval), citations preserved.
    #              Forces LightRAG on every run regardless of corpus size — best with a funded
    #              or local (Ollama/vLLM) LLM. Degrades to hybrid on any failure, never crashes.
    #   auto     = LightRAG when it's installed, a real LLM key is set, AND the corpus is large
    #              enough to benefit (>= lightrag_min_provisions, live-crawl scale); else hybrid.
    #              Tiny sample runs stay on hybrid (grade-all already covers them) so they don't
    #              pay the KG-build cost for no recall gain.
    # Default HYBRID: it needs no LLM and is fast + reliable. LightRAG's KG build calls the
    # indexing LLM once per provision, so on a free/rate-limited key it stalls then yields an
    # empty graph ("KG empty → falling back to hybrid") — wasting minutes before the real
    # grading even starts. Opt into 'lightrag'/'auto' only with a funded or local LLM.
    retriever: str = "hybrid"
    lightrag_min_provisions: int = 40          # auto-threshold: below this, auto uses hybrid
    lightrag_workdir: str = "data/cache/lightrag"

    # web-search discovery — keyless scraping rate-limits; a Serper key (serper.dev,
    # free tier) gives reliable Google deep-links. Falls back to DuckDuckGo/Mojeek.
    serper_api_key: str = ""

    # Search results are cached to disk so one run's repeated queries do not re-hit a
    # rate-limited engine. They had NO expiry, while document bodies expire after
    # fetch_ttl_hours — so on 2026-09-07 `data/cache/_search.json` held 890 queries last
    # written 2026-08-31, and Singapore (whose only lane is web search) was replaying them
    # while every live engine was down. A week-old cache is not a live run, and the panel's
    # 15 October test is sealed. 0 disables the cache entirely.
    search_cache_max_age_days: float = 7.0

    # sample kit (RDTII Round-1 Database) for KNOWN/NEW tagging. Empty = auto-discover.
    sample_kit_path: str = ""

    # Zone 3 (optional, OPT-IN) — assign each mapped measure an RDTII Raw Score (0/0.5/1) +
    # Impact, and emit the supplementary Database-shaped scored CSV. Off by default so the
    # mandatory flow stays lean (one extra LLM call per mapping); enable per run via the
    # dashboard toggle, the CLI --score flag, or SCORING_ENABLED=true. The score is NEVER
    # written into the official 14-col submission CSV (see NOTES_FOR_JUDGES.md).
    scoring_enabled: bool = False

    # Absence findings (backend/pipeline/absence.py). The panel's analysts do not leave an
    # indicator blank when a measure does not exist: they cite the provision that SHOWS it is not
    # imposed and score it as absent. On → an indicator with no accepted measure gets a second,
    # bounded question to the grader over its own shortlist, and the provisions that answer it are
    # exported as absence rows. Off → exactly the "No provision found" row alone (ablation).
    # ON because it was measured (2026-12-22, Qwen4 on `ml`, September runs of nine economies,
    # tools/replay_absence.py): cited absences hit 0 → 4 of 86, 18 of the 24 bare rows gained a
    # citation, no new false absence, for 144 calls over nine runs.
    absence_findings: bool = True
    # Also ask whether the general framework law shows an absence when OTHER laws did yield a
    # measure for the indicator. The panel does this too, but only for a minority of the
    # indicators it found measures for. OFF because of the same measurement: 4 more hits, against
    # 6 more indicators where we state an absence and the key has only measures.
    absence_alongside_measures: bool = False
    # Bounds, per indicator: provisions asked about (one LLM call each) and rows exported.
    absence_max_provisions: int = 12
    absence_max_rows: int = 3

    @property
    def db_path(self) -> Path:
        p = (ROOT / self.veritrade_db) if not Path(self.veritrade_db).is_absolute() else Path(self.veritrade_db)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def sqlalchemy_url(self) -> str:
        """DATABASE_URL when set (cloud Postgres), else the local SQLite file."""
        if self.database_url.strip():
            return self.database_url.strip()
        return f"sqlite:///{self.db_path.as_posix()}"

    @property
    def output_path(self) -> Path:
        p = (ROOT / self.output_dir) if not Path(self.output_dir).is_absolute() else Path(self.output_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def source_store_path(self) -> Path:
        """Where the cited laws are kept for checking quotes. Never created here: a server share
        that is not mounted must read as "not stored", not as a new empty folder."""
        d = self.source_store_dir.strip()
        if not d:
            return self.output_path
        return Path(d) if Path(d).is_absolute() else ROOT / d

    @property
    def cache_path(self) -> Path:
        p = (ROOT / self.cache_dir) if not Path(self.cache_dir).is_absolute() else Path(self.cache_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
