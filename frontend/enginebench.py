"""Engines and settings: which model judges the law, and what reads a scanned page.

Two questions, each answered by one choice. There used to be twelve cards on this screen,
every one with four facts and a button, and an administrator had to know what a "route" was
before changing a model. Now each question offers the two or three answers people use, says
what each is good for in the figures we measured, and keeps the rest behind one more click.

**No unmeasured numbers.** Reader figures come from `data/benchmarks/ocr_bench.json`, written by
`tools/bench_ocr.py`. Model figures are from the grader bench (docs/ARCHITECTURE.md) and the
README's cost table. Where nothing was measured the screen says so.

The choice lives in plain session keys (`llm_provider`, `llm_model`, `ocr_provider`), not in the
widgets: Streamlit forgets a widget's value as soon as its screen is left.
"""
from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from backend.config import settings
from backend.providers import registry as reg

from . import shell

_BENCH = Path(__file__).resolve().parent.parent / "data" / "benchmarks" / "ocr_bench.json"

OCR_NAME = {"rapidocr": "RapidOCR", "markitdown": "MarkItDown", "paddle": "PaddleOCR",
            "azure": "Azure Document Intelligence", "tesseract": "Tesseract",
            "mock": "Practice reader"}
#: What a reader is for, in words. Its figures are read from the bench file, never typed here.
OCR_FOR = {
    "rapidocr": "Reads scanned pages on this computer.",
    "paddle": "Reads scanned pages on this computer. The most accurate, and very slow.",
    "markitdown": "Copies the text a PDF already contains. It cannot read a scan at all.",
    "azure": "A paid cloud service. Pages are sent to Microsoft.",
    "tesseract": "A classic open-source reader that has to be installed separately.",
    "mock": "Replays stored text. For practice only, never for a real result.",
}
OCR_MAIN = ("rapidocr", "paddle")

PROVIDER_NAME = {"openrouter": "OpenRouter", "anthropic": "Anthropic", "openai": "OpenAI",
                 "gemini": "Google", "local": "Your own server", "mock": "Practice, no model"}
_ENV = {"openrouter": "OPENROUTER_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
        "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}
_WHERE = {"openrouter": "openrouter.ai/keys", "anthropic": "console.anthropic.com",
          "openai": "platform.openai.com/api-keys", "gemini": "aistudio.google.com/apikey"}

#: A readable name for the models people here actually pick. Anything else shows its own id.
_MODEL_NAME = {"deepseek/deepseek-v4-flash": "DeepSeek V4 Flash",
               "google/gemini-3.7-flash": "Gemini 3.7 Flash"}
#: Measured on the 28-row grader bench and on real runs. A model with no entry says
#: "not measured here" instead of borrowing a figure.
_MODEL_FACTS = {
    "deepseek/deepseek-v4-flash": "Right on 28 of 28 test rows. About US$0.10 to 0.50 and 3 to 7 "
                                  "minutes per topic. Open weights.",
    "google/gemini-3.7-flash": "Right on 28 of 28 test rows. About US$0.50 to 1.40 per topic. "
                               "Closed model, useful as a second opinion.",
}

_UNCONFIGURED_LOCAL = "http://localhost:11434/v1"


# ── the current choice, read by the Run and Compare screens ──────────────────────────
def standard() -> tuple[str, str]:
    return settings.declared_engine_a_provider, settings.declared_engine_a_model


def second() -> tuple[str, str]:
    return settings.declared_engine_b_provider, settings.declared_engine_b_model


def current_llm() -> tuple[str, str | None]:
    """(provider, model) the next analysis will use."""
    provider = st.session_state.get("llm_provider")
    if provider in reg.LLM_PROVIDERS:
        return provider, st.session_state.get("llm_model")
    if settings.llm_provider not in reg.LLM_PROVIDERS:
        return standard()
    model = {"openrouter": settings.openrouter_model,
             "local": settings.local_llm_model}.get(settings.llm_provider)
    return settings.llm_provider, model


def current_ocr() -> str:
    name = st.session_state.get("ocr_provider", settings.ocr_provider)
    return name if name in reg.OCR_PROVIDERS else settings.ocr_provider


def choose_llm(provider: str, model: str | None) -> None:
    st.session_state["llm_provider"], st.session_state["llm_model"] = provider, model


def model_name(provider: str, model: str | None) -> str:
    if provider == "mock":
        return PROVIDER_NAME["mock"]
    return _MODEL_NAME.get(model or "", model or PROVIDER_NAME.get(provider, provider))


def model_choices() -> list[tuple[str, str | None]]:
    """What the Compare screen offers: the declared pair, the current choice, your own server,
    then the other models one OpenRouter key reaches."""
    out = [standard(), second(), current_llm()]
    if _local_ready():
        out.append(("local", settings.local_llm_model))
    out += [("openrouter", m) for m in reg.OPENROUTER_MODELS]
    return list(dict.fromkeys(out)) + [("mock", None)]


def key_for(provider: str) -> str | None:
    """A key typed on this screen, for this session only. None means "use the configured one"."""
    return (st.session_state.get("engine_keys") or {}).get(provider) or None


def problem(provider: str) -> str | None:
    """Why this provider cannot run now, in words, or None. Without this check a run with no key
    falls back to the practice grader and looks like a result."""
    av = reg.llm_availability(provider, api_key=key_for(provider))
    if av.ready:
        return None
    if av.note.startswith("pip install"):
        return f"{PROVIDER_NAME.get(provider, provider)} is not installed here ({av.note})."
    return f"{PROVIDER_NAME.get(provider, provider)} has no API key."


def _local_ready() -> bool:
    url = (settings.local_llm_base_url or "").strip().rstrip("/")
    return bool(url) and url != _UNCONFIGURED_LOCAL.rstrip("/")


# ── the model ────────────────────────────────────────────────────────────────────────
def _facts(provider: str, model: str | None) -> str:
    return _MODEL_FACTS.get(model or "", "Not measured here.")


def own_server_note() -> str:
    """Built from what is CONFIGURED, never from what we happen to run: a model name or a host in
    the code would be a false statement on anyone else's machine."""
    if not _local_ready():
        lead = "Not set yet: choose this, then fill in the server address."
    else:
        host = settings.local_llm_base_url.split("//", 1)[-1].split("/", 1)[0]
        lead = f"{settings.local_llm_model or 'No model named yet'} at {host}."
    return f"{lead} No bill, and text stays on your network. Not measured here."


def _model_section() -> None:
    shell.heading("Which model judges the law")
    provider, model = current_llm()
    kinds = {"standard": standard(), "second": second()}
    now = next((k for k, v in kinds.items() if v == (provider, model)), None)
    now = now or ("own" if provider == "local" else "other")
    titles = {"standard": f"Standard: {model_name(*standard())}",
              "second": f"Second model: {model_name(*second())}",
              "own": "Your own server", "other": "Another provider or model"}
    notes = [f"{_facts(*standard())} Text is sent to {PROVIDER_NAME[standard()[0]]}.",
             f"{_facts(*second())} Text is sent to {PROVIDER_NAME[second()[0]]}.",
             own_server_note(),
             "Anthropic, OpenAI, Google, any other OpenRouter model, or practice without a model."]
    with st.container(key="cards_model"):
        kind = st.radio("Model", list(titles), index=list(titles).index(now), captions=notes,
                        format_func=titles.get, key="eng_model", horizontal=True,
                        label_visibility="collapsed")
    if kind in kinds:
        choose_llm(*kinds[kind])
    elif kind == "own":
        _own_server()
    else:
        _other_model(provider, model)
    _key_field(current_llm()[0])


def _own_server() -> None:
    c1, c2 = st.columns(2)
    url = c1.text_input("Server address", value=settings.local_llm_base_url, key="eng_local_url",
                        help="Any OpenAI-compatible server: Ollama, vLLM, llama.cpp, LM Studio. "
                             "For Ollama on this computer: http://localhost:11434/v1")
    model = c2.text_input("Model name on that server", value=settings.local_llm_model,
                          key="eng_local_model")
    settings.local_llm_base_url = url.strip()
    choose_llm("local", model.strip() or None)


def _other_model(provider: str, model: str | None) -> None:
    providers = [p for p in ("openrouter", "anthropic", "openai", "gemini", "mock")
                 if p in reg.LLM_PROVIDERS]
    providers += [p for p in reg.LLM_PROVIDERS if p not in providers and p != "local"]
    c1, c2 = st.columns(2)
    p = c1.selectbox("Provider", providers, key="eng_provider",
                     index=providers.index(provider) if provider in providers else 0,
                     format_func=lambda x: PROVIDER_NAME.get(x, x))
    if p == "mock":
        c2.caption("Keyword rules instead of a model. It mixes up similar indicators, so use it "
                   "to practise, never for a real result.")
        choose_llm("mock", None)
        return
    if p == "openrouter":
        declared = {standard()[1], second()[1]}
        models = [m for m in reg.OPENROUTER_MODELS if m not in declared] or list(reg.OPENROUTER_MODELS)
        m = c2.selectbox("Model", models, key="eng_or_model",
                         index=models.index(model) if model in models else 0)
    else:
        default = {"anthropic": settings.anthropic_model, "openai": settings.openai_model,
                   "gemini": getattr(settings, "gemini_model", "gemini-2.5-flash")}.get(p, "")
        m = c2.text_input("Model", key=f"eng_model_{p}",
                          value=model if p == provider and model else default,
                          help="Type the model id exactly as your account names it.").strip()
    choose_llm(p, m or None)


def _key_field(provider: str) -> None:
    env = _ENV.get(provider)
    if not env:
        return
    if getattr(settings, env.lower(), None):
        st.caption(f"The {PROVIDER_NAME[provider]} key is set on this server. Nothing to add.")
        return
    keys = st.session_state.setdefault("engine_keys", {})
    typed = st.text_input(f"{PROVIDER_NAME[provider]} API key", type="password",
                          value=keys.get(provider, ""), key=f"eng_key_{provider}",
                          help=f"Get one at {_WHERE[provider]}. It is kept for this session only and "
                               f"never written to disk or to an exported file.")
    keys[provider] = typed.strip()
    if not keys[provider]:
        st.warning(f"No key yet, so this model cannot run. Paste one above, or set {env} on the "
                   f"server.")


# ── the reader ───────────────────────────────────────────────────────────────────────
def bench() -> dict:
    try:
        return json.loads(_BENCH.read_text(encoding="utf-8")).get("engines") or {}
    except (OSError, ValueError):
        return {}


def ocr_facts(name: str, rows: dict | None = None) -> str:
    """The measured figures of one reader, as a sentence."""
    row = (bench() if rows is None else rows).get(name)
    if name in ("mock", "markitdown"):
        return ""
    if not row or row.get("cer") is None:
        return "Not measured here."
    spp = row.get("seconds_per_page") or 0
    speed = f"{spp:.0f} seconds" if spp < 90 else f"{spp / 60:.0f} minutes"
    return f"{row['cer']:.1%} of characters wrong on our test scan, about {speed} a page."


def _reader_section(note: str) -> None:
    shell.heading("What reads a scanned page")
    current, rows = current_ocr(), bench()
    main = [n for n in OCR_MAIN if reg.ocr_availability(n).ready]
    if current not in main:
        main.append(current)
    titles = {n: f"{'Standard: ' if n == 'rapidocr' else ''}{OCR_NAME.get(n, n)}" for n in main}
    titles["other"] = "Another reader"
    with st.container(key="cards_reader"):
        pick = st.radio("Reader", [*main, "other"], index=main.index(current),
                        format_func=titles.get, key="eng_reader", horizontal=True,
                        captions=[f"{OCR_FOR.get(n, '')} {ocr_facts(n, rows)}".strip() for n in main]
                        + ["Text-only PDFs, cloud services, practice."],
                        label_visibility="collapsed")
    if pick == "other":
        rest = [n for n in reg.OCR_PROVIDERS if n not in main]
        ready = [n for n in rest if reg.ocr_availability(n).ready]
        for n in rest:
            state = "" if n in ready else f" Not installed here ({reg.ocr_availability(n).note})."
            st.markdown(f'<p class="vt-small"><b>{OCR_NAME.get(n, n)}</b>. {OCR_FOR.get(n, "")} '
                        f'{ocr_facts(n, rows)}{state}</p>', unsafe_allow_html=True)
        if ready:
            chosen = st.selectbox("Use", ready, index=None, placeholder="Choose a reader",
                                  format_func=lambda n: OCR_NAME.get(n, n), key="eng_reader_other")
            if chosen:
                st.session_state["ocr_provider"] = chosen
                st.session_state.pop("eng_reader", None)
                st.rerun()
    elif pick != current:
        st.session_state["ocr_provider"] = pick
        st.rerun()
    if note:
        st.markdown(f'<p class="vt-small">{note}</p>', unsafe_allow_html=True)


def language_note(economy: str) -> str:
    """What the reader will actually load for this country. The engine alone does not decide the
    result, the model for the script does."""
    from backend.schemas import ECONOMY_UN_NAME                       # noqa: PLC0415
    name = ECONOMY_UN_NAME.get(economy, economy)
    try:
        from backend.providers.ocr_languages import (                 # noqa: PLC0415
            is_validated, ocr_code, profile_for)
        prof, model = profile_for(economy), ocr_code(current_ocr(), economy)
        if model:
            tail = "" if is_validated(economy) else " Its accuracy on that script has not been tested."
            return f"For {name} it reads {prof.script} script.{tail}"
        best = OCR_NAME.get(prof.preferred[0], prof.preferred[0]) if prof.preferred else "another one"
        return (f"This reader cannot read {prof.script} script, which {name} uses. "
                f"Choose {best} for that country.")
    except Exception:  # noqa: BLE001 - an advisory line must never break the screen
        return ""


def render(user) -> None:
    shell.lead("These choices apply to the next analysis. Results already stored keep the model "
               "they were made with.")
    _model_section()
    economy = st.session_state.get("economy")
    _reader_section(language_note(economy) if economy else "")
    shell.heading("Second check of every quote")
    st.markdown('<p class="vt-small">'
                + (f"On. Before a result is accepted, <b>{settings.verify_model}</b> checks each part "
                   f"of the legal test against the quoted words." if settings.verify_enabled else
                   "Off. Results are accepted on the first model's judgement alone.")
                + " This is set on the server.</p>", unsafe_allow_html=True)
