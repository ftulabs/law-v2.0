"""A local provider configured for a model the server does not serve must stop on call one.

2026-12-19: the team's vLLM host moved from Qwen3.6-35B-A3B to Qwen4-35B-A3B while `.env`
still named the old id. vLLM answers 404, each call raised an ordinary exception, and the
mapper only gave up after 25 of them — then wrote a finished-looking CSV of "Not assessed"
rows. The preflight asks `/v1/models` once and raises `LLMTerminalError`, which the mapper
treats as terminal on the first call.
"""
from types import SimpleNamespace

import pytest

from backend.providers.llm_base import LLMTerminalError
from backend.providers.llm_local import LocalLLM


class _Models:
    def __init__(self, ids, calls):
        self._ids, self._calls = ids, calls

    def list(self):
        self._calls.append(1)
        if isinstance(self._ids, Exception):
            raise self._ids
        return SimpleNamespace(data=[SimpleNamespace(id=i) for i in self._ids])


class _Client:
    """Stands in for openai.OpenAI: `/v1/models` and one chat completion."""

    def __init__(self, ids, answer='{"relevant": true}'):
        self.model_calls: list = []
        self.chat_calls: list = []
        self.models = _Models(ids, self.model_calls)
        outer = self

        class _Completions:
            def create(self, **kw):
                outer.chat_calls.append(kw)
                msg = SimpleNamespace(content=answer)
                return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        self.chat = SimpleNamespace(completions=_Completions())

    def with_options(self, **_kw):
        return self


def _llm(clients, model="Qwen4-35B-A3B"):
    llm = LocalLLM(",".join(f"http://n{i}:8082/v1" for i in range(len(clients))), model)
    llm._clients = clients
    llm._url_of = {id(c): f"http://n{i}:8082/v1" for i, c in enumerate(clients)}
    llm._reset_rotation()
    return llm


def test_wrong_model_id_raises_terminal_naming_both_ids():
    c = _Client(["Qwen4-35B-A3B"])
    llm = _llm([c], model="Qwen3.6-35B-A3B")
    with pytest.raises(LLMTerminalError) as e:
        llm.complete_json("s", "u")
    assert e.value.kind == "model"
    assert "Qwen3.6-35B-A3B" in str(e.value) and "Qwen4-35B-A3B" in str(e.value)
    assert c.chat_calls == []                  # the doomed grading call is never sent


def test_right_model_id_grades_and_asks_models_only_once():
    c = _Client(["Qwen4-35B-A3B"])
    llm = _llm([c])
    assert llm.complete_json("s", "u") == {"relevant": True}
    assert llm.complete_json("s", "u") == {"relevant": True}
    assert len(c.model_calls) == 1
    assert len(c.chat_calls) == 2


def test_the_refusal_is_remembered_without_asking_again():
    c = _Client(["other"])
    llm = _llm([c], model="m")
    for _ in range(3):
        with pytest.raises(LLMTerminalError):
            llm.complete_json("s", "u")
    assert len(c.model_calls) == 1


def test_a_node_that_cannot_answer_the_question_does_not_block_the_run():
    """Unreachable `/v1/models`, or an empty list, is not knowledge — fall through."""
    for ids in (ConnectionError("refused"), []):
        c = _Client(ids)
        llm = _llm([c], model="m")
        assert llm.complete_json("s", "u") == {"relevant": True}


def test_one_node_in_a_pool_missing_the_model_stops_the_run():
    good, bad = _Client(["m"]), _Client(["something-else"])
    llm = _llm([good, bad], model="m")
    with pytest.raises(LLMTerminalError) as e:
        llm.complete_json("s", "u")
    assert "http://n1:8082/v1" in str(e.value)


def test_mapper_stops_on_the_first_call_with_a_wrong_model(monkeypatch):
    """End to end through `map_provisions`: one failed call, the rest not attempted."""
    from backend.config import settings
    from backend.pipeline import mapping
    from backend.rdtii import get_indicators
    from backend.schemas import Economy, Provision

    monkeypatch.setattr(settings, "verify_enabled", False, raising=False)
    monkeypatch.setattr(mapping.grade_cache, "get", lambda *a, **k: None)
    monkeypatch.setattr(mapping.grade_cache, "put", lambda *a, **k: None)
    c = _Client(["Qwen4-35B-A3B"])
    llm = _llm([c], model="Qwen3.6-35B-A3B")
    monkeypatch.setattr(llm, "suggested_concurrency", lambda: 1)
    provs = [Provision(provision_id=f"p{i}", doc_id="d", economy=Economy.SG,
                       law_name="Test Act", article_section=f"Section {i}",
                       verbatim_snippet=f"Personal data may be transferred abroad {i}.",
                       source_url="https://example.invalid/")
             for i in range(5)]
    lines: list[str] = []
    gaps: dict = {}
    out = mapping.map_provisions("run-test", provs, 6, get_indicators(6), llm=llm,
                                 log=lines.append, gaps=gaps)
    assert out == []
    assert c.chat_calls == []
    assert any("[error] grading stopped after 1 failed call" in s for s in lines), lines
    assert gaps                                 # every indicator reported as not assessed
