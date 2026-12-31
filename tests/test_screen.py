"""The screening adds candidates to the ranked shortlist; it accepts nothing and removes nothing."""
from __future__ import annotations

import pytest

from backend.config import settings
from backend.pipeline import mapping, retrieval, screen
from backend.providers.llm_base import LLMTerminalError
from backend.rdtii import get_indicators
from backend.schemas import Provision


def _prov(n: int, text: str = "The Minister may appoint a clerk.", doc: str = "d1") -> Provision:
    return Provision(provision_id=f"{doc}#p{n}", doc_id=doc, economy="SG", law_name=f"Act {doc}",
                     article_section=f"Section {n}", verbatim_snippet=text,
                     source_url=f"https://example.gov/{doc}")


class _LLM:
    name, model_version = "stub", "stub-screen"

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def suggested_concurrency(self):
        return 2

    def pool_report(self):
        return ""

    def complete_json(self, system, user):
        self.prompts.append((system, user))
        return self.answer(system, user)


@pytest.fixture(autouse=True)
def _plain(monkeypatch):
    monkeypatch.setattr(settings, "grading_cache_enabled", False)
    monkeypatch.setattr(retrieval, "_dense_scores", lambda *a, **k: None)
    monkeypatch.setattr(retrieval, "_cross_scores", lambda *a, **k: None)


def test_batches_keep_one_law_together_and_read_a_long_provision_whole():
    long = "x" * 15_000 + "END"
    got = screen.batches([_prov(1), _prov(2), _prov(1, doc="d2"), _prov(2, long, doc="d2")])
    assert [[p.provision_id for p, _ in b] for b in got][:2] == [["d1#p1", "d1#p2"], ["d2#p1"]]
    pieces = [t for b in got for p, t in b if p.provision_id == "d2#p2"]
    assert len(pieces) == 3 and pieces[-1].endswith("END")
    assert all(len(b) == 1 for b in got[2:])


def test_answer_reading_ignores_what_was_not_asked():
    batch = [(_prov(1), "a"), (_prov(2), "b")]
    got = screen.read_answer({"1": ["6.4", "9.9"], "2": "7.3", "7": ["7.1"], "read": 2}, batch)
    assert dict(got) == {"P6-I4": {"d1#p1"}, "P7-I3": {"d1#p2"}}
    assert screen.read_answer({}, batch) == {}
    assert screen.read_answer({"_parse_error": True}, batch) is None


def test_an_article_number_used_as_the_key_still_names_its_provision():
    batch = [(_prov(28), "a"), (_prov(29), "b")]
    assert screen.read_answer({"28": ["6.4"], "30": ["7.1"]}, batch) == {"P6-I4": {"d1#p28"}}
    assert screen.read_answer({"28.1": ["7.1"], "read": 1}, batch[:1]) == {"P7-I1": {"d1#p28"}}


def test_an_answer_that_counts_on_for_ever_keeps_what_it_said_first():
    cut = {"_parse_error": True, "_raw": '{"1":["7.3"],"2":["7.3","6.4"],"3":["7.'}
    assert screen.whole(cut) == {"1": ["7.3"], "2": ["7.3", "6.4"]}
    lost = {"_parse_error": True, "_raw": "I cannot"}
    assert screen.whole(lost) is lost


def test_an_empty_answer_is_kept_in_the_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "grading_cache_enabled", True)
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path), raising=False)
    monkeypatch.setattr(screen.grade_cache, "_dir", lambda: tmp_path)
    llm = _LLM(lambda s, u: {})
    screen.screen([_prov(1)], llm)
    screen.screen([_prov(1)], llm)
    assert len(llm.prompts) == 1


def test_a_dead_host_stops_the_screening_and_is_reported():
    def dead(s, u):
        raise LLMTerminalError("gone", kind="connection", hint="")
    said = []
    llm = _LLM(dead)
    assert screen.screen([_prov(i, doc=f"d{i}") for i in range(40)], llm, said.append) == {}
    assert len(llm.prompts) <= 2
    assert any("40 of 40" in s for s in said)


def test_a_screened_provision_is_graded_however_low_it_ranks(monkeypatch):
    monkeypatch.setattr(settings, "retrieval_budget_enabled", False)
    monkeypatch.setattr(settings, "retrieve_max_top_k", 5)
    monkeypatch.setattr(settings, "retrieve_top_k", 5)
    provs = [_prov(i, "A public officer may intercept communications and access data.")
             for i in range(100)]
    provs.append(_prov(999, "Kuasa memintas."))
    asked = []

    def answer(system, user):
        if system == screen.SYSTEM:
            for line in user.split("\n\n"):
                if "Kuasa" in line:
                    return {line[1:line.index("]")]: ["7.5"]}
            return {}
        asked.append(user)
        return {"satisfies_target": False, "better_sibling": None, "relevant": False}
    inds = [i for i in get_indicators(7) if i.indicator_id in ("P7-I5", "P7-I3")]
    lists: dict = {}
    mapping.map_provisions("r", provs, 7, inds, llm=_LLM(answer), shortlists=lists)
    ids = {k: [r.provision.provision_id for r in v] for k, v in lists.items()}
    assert "d1#p999" in ids["P7-I5"] and len(ids["P7-I5"]) == 6
    assert "d1#p999" not in ids["P7-I3"]
    assert sum("Kuasa" in u for u in asked) == 1


def test_not_used_by_the_mock_grader_or_on_a_small_corpus():
    llm = _LLM(None)
    assert screen.wanted(llm, 5_000)
    assert not screen.wanted(llm, settings.grade_all_max_provisions)
    llm.name = "mock"
    assert not screen.wanted(llm, 5_000)


def test_a_quoted_check_outranks_the_word_list(monkeypatch):
    """ "Kept at the registered office" holds no word of the pillar's list, and is local storage."""
    text = "Every company shall keep a register of its members at its registered office."
    assert not mapping.confidence.topical_grounded(text, 6)
    ind = [i for i in get_indicators(6) if i.indicator_id == "P6-I2"]

    def row(check):
        monkeypatch.setattr(mapping, "verify_mapping", lambda *a: mapping._Verdict(check, "why"))
        llm = _LLM(lambda s, u: {"satisfies_target": True, "better_sibling": None, "relevant": True,
                                 "legal_match": 0.9, "scope_alignment": 1.0, "rationale": "x"})
        return mapping.map_provisions("r", [_prov(1, text)], 6, ind, llm=llm)[0]
    assert row(True).review_status.value != "quarantined"
    assert row(None).review_status.value == "quarantined"


def test_screening_brings_a_law_a_few_provisions_of_7_1_and_no_more():
    provs = [_prov(i, f"Clause {i} on personal data, consent and privacy.") for i in range(1, 13)]
    every = {p.provision_id for p in provs}

    def size(ind):
        return len(mapping._diverse_shortlist(ind, provs, 1, 0, lambda *_: None, also=every))
    assert size("P7-I1") == screen.PER_LAW["P7-I1"] == 3
    assert size("P7-I2") == 12


def test_an_article_with_a_raised_number_does_not_stop_the_run():
    """Mongolia inserts articles as "19¹". Python calls "¹" a digit and cannot read it as a number:
    the first pillar-4 run on 2027-01-01 ended there."""
    from types import SimpleNamespace as N
    batch = [(N(article_section=a, provision_id=a), "") for a in ("Article 19", "Article 19¹", "Article 20")]
    assert screen._item("19¹", batch) == 1 and screen._item("4¹", batch) is None
