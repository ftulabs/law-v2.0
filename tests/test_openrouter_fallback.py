"""A `:free` or no-fallback OpenRouter run never reaches another (paid) model.

`_candidates()` appended the paid pool to every chosen model, so a free model that stayed 429
past its retries was answered — and billed — by a paid one, with nothing in the log. The HTTP
layer here is a stub: no network, no key."""
from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.pipeline import mapping
from backend.providers import llm_openrouter as orr
from backend.providers import registry
from backend.rdtii import get_indicators
from backend.schemas import Economy, Provision
from tools.free_grader_probe import load_run_cases

FREE = "some/model:free"
PAID = "deepseek/deepseek-v4-flash"


class _RateLimited:
    """Every request answers 429; records which model was asked."""
    def __init__(self):
        self.models = []

    def create(self, **kw):
        self.models.append(kw["model"])
        err = Exception("Error code: 429 - rate limit exceeded")
        err.status_code = 429
        raise err


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_provider_order", "")
    monkeypatch.setattr(settings, "openrouter_rate_limit_retries", 2)
    monkeypatch.setattr(orr.time, "sleep", lambda s: None)


def _llm(model):
    http = _RateLimited()
    llm = orr.OpenRouterLLM("sk-test", model)
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=http))
    return llm, http


def test_default_still_falls_back_for_a_paid_model(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_fallback_enabled", True)
    llm, http = _llm(PAID)
    with pytest.raises(RuntimeError):
        llm.complete_json("s", "u")
    assert set(http.models) == {PAID, *registry.OPENROUTER_PAID_MODELS}


@pytest.mark.parametrize("model,enabled", [(FREE, True), (FREE, False), (PAID, False)])
def test_only_the_chosen_model_is_asked(monkeypatch, model, enabled):
    monkeypatch.setattr(settings, "openrouter_fallback_enabled", enabled)
    llm, http = _llm(model)
    with pytest.raises(RuntimeError):
        llm.complete_json("s", "u")
    assert http.models == [model, model]          # the two 429 retries, nothing else


def test_env_name(monkeypatch):
    from backend.config import Settings
    monkeypatch.setenv("OPENROUTER_FALLBACK_ENABLED", "false")
    assert Settings().openrouter_fallback_enabled is False


def test_the_failure_reaches_the_failed_call_count(monkeypatch):
    llm, http = _llm(FREE)
    monkeypatch.setattr(settings, "retriever", "hybrid")
    monkeypatch.setattr(mapping.grade_cache, "get", lambda *a: None)
    prov = Provision(provision_id="p1", doc_id="d1", economy=Economy("SG"), law_name="Act",
                     article_section="s 1", source_url="https://x.test/a",
                     verbatim_snippet="Personal data shall not be transferred outside Singapore.")
    logs: list[str] = []
    mapping.map_provisions("t", [prov], 6, get_indicators(6), llm=llm, log=logs.append)
    assert any("[warn]" in ln and "LLM call(s) failed" in ln for ln in logs), logs
    assert set(http.models) == {FREE}             # no paid grader, checker or panel


def test_paid_helpers_are_not_used_by_a_free_run(monkeypatch):
    monkeypatch.setattr(settings, "verify_model", "deepseek/deepseek-v4-pro-0813")
    monkeypatch.setattr(settings, "crosscheck_enabled", True)
    llm, _ = _llm(FREE)
    assert mapping._checker_llm(llm, lambda m: None) is llm
    assert mapping._build_crosscheck(llm, lambda m: None)[0] is None


def test_run_output_rows_become_cases(tmp_path):
    path = tmp_path / "run.csv"
    path.write_text(
        "Economy,Law Name,Indicator ID,Article / Section,Verbatim Snippet,Source URL\n"
        "Thailand,L,6.1,s 1,text a,u\nThailand,L,6.1,s 2,text b,u\n"
        "Thailand,L,7.2,s 3,text c,u\nSingapore,L,6.1,s 4,text d,u\n"
        "Mongolia,L,7.5,s 5,,u\n", encoding="utf-8")
    cases = load_run_cases([str(path)], per_file=2)
    assert [(c["economy"], c["indicator_id"], c["text"]) for c in cases] == [
        ("TH", "P6-I1", "text a"), ("TH", "P7-I2", "text c")]
