"""Absence findings: stating, with a citation, that a measure is not there.

Every law, article and quote below is invented.
"""
from __future__ import annotations

import csv

import pytest

from backend.config import settings
from backend.pipeline import absence, orchestrator
from backend.pipeline.retrieval import Retrieved
from backend.providers.llm_base import LLMTerminalError
from backend.rdtii import get_indicator, get_indicators
from backend.schemas import (ABSENCE_NOTE_PREFIX, SUBMISSION_COLUMNS, DiscoveryTag, Economy,
                             EvidenceMapping, Provision, ReviewStatus, is_absence_note)

TRANSFER = ("A controller may send personal data to another country where the person consents "
            "or the recipient gives comparable protection.")


def _prov(pid, text=TRANSFER, law="Data Shield Act 2001", sec="Section 26", doc="d1"):
    return Provision(provision_id=pid, doc_id=doc, economy=Economy.SG, law_name=law,
                     article_section=sec, verbatim_snippet=text, source_url="https://x.example/1")


def _map(prov, ind, status=ReviewStatus.AUTO_ACCEPTED, **kw):
    return EvidenceMapping(
        mapping_id=f"m-{ind}-{prov.provision_id}", run_id="r", economy=Economy.SG,
        pillar=int(ind[1]), indicator_id=ind, law_name=prov.law_name,
        article_section=prov.article_section, verbatim_snippet=prov.verbatim_snippet,
        source_url=prov.source_url, mapping_rationale="", confidence_score=0.9,
        discovery_tag=DiscoveryTag.NEW, review_status=status, provision_id=prov.provision_id, **kw)


def _yes(quote="may send personal data to another country", basis="permits_opposite", **kw):
    return {"imposes_measure": False, "basis": basis, "shows_absence": True, "quote": quote,
            "strength": 0.9, "statement": "This Section permits transfer on consent.", **kw}


class _LLM:
    name, model_version = "local", "test-model"

    def __init__(self, answer):
        self.answer, self.seen = answer, []

    def suggested_concurrency(self):
        return 1

    def complete_json(self, system, user):
        self.seen.append(user)
        out = self.answer(user) if callable(self.answer) else self.answer
        if isinstance(out, Exception):
            raise out
        return out


def _find(llm, provs, mappings=(), inds=("P6-I1",), short=None, **kw):
    short = short or {i: [Retrieved(p, 0.5, p.verbatim_snippet, []) for p in provs] for i in inds}
    return absence.find_absences("r", [get_indicator(i) for i in inds], provs, list(mappings),
                                 short, llm, **kw)


def test_an_absence_row_cites_the_provision_and_says_what_it_is():
    rows, rep = _find(_LLM(_yes()), [_prov("p1")], with_score=True)
    m = rows[0]
    assert rep.calls == 1 and len(rows) == 1
    assert (m.finding, m.law_name, m.article_section) == ("absence", "Data Shield Act 2001",
                                                          "Section 26")
    assert m.verbatim_snippet == TRANSFER and m.raw_score == 0.0
    assert is_absence_note(m.notes) and "1 document examined" in m.notes
    assert "ABSENCE" in m.mapping_rationale and len(m.mapping_rationale) <= 300
    assert m.review_status == ReviewStatus.PENDING_REVIEW
    assert settings.conf_review_floor <= m.confidence_score < settings.conf_auto_accept


def test_the_absence_score_follows_the_polarity():
    assert absence.absence_score("P6-I1") == 0.0 and absence.absence_score("P7-I2") == 1.0


@pytest.mark.parametrize("bad", [
    _yes(quote="shall not leave the country"),          # words that are not in the snippet
    _yes(quote=None), _yes(basis="none"), _yes(basis="my own idea"),
    _yes(strength=0.3), _yes(strength="high"),
    _yes(imposes_measure=True), _yes(shows_absence=False), {"_parse_error": True}, {}, None])
def test_an_answer_that_cannot_stand_as_a_citation_is_dropped(bad):
    assert absence.read_verdict(bad, TRANSFER) is None


def test_an_indicator_with_a_measure_is_not_asked_about_unless_switched_on():
    p1, p2 = _prov("p1"), _prov("p2", law="Ledger Act 1990")
    general = _map(_prov("g1", sec="Section 3"), "P7-I1")     # marks the general law
    maps = [_map(p2, "P6-I1"), general]
    llm = _LLM(_yes())
    assert _find(llm, [p1, p2], maps, alongside=False)[0] == [] and llm.seen == []
    rows, _ = _find(llm, [p1, p2], maps, alongside=True)
    assert [m.law_name for m in rows] == ["Data Shield Act 2001"]        # never the measure's law
    assert "this law does not impose" in rows[0].notes


def test_alongside_a_measure_only_the_general_law_is_asked_about():
    """The key pairs a measure row (a sectoral law) with an absence row (the general law). So the
    question is not asked when the general law itself imposes the measure, when no general law was
    recognised, or for an indicator that says "no framework exists"."""
    shield, ledger = _prov("s1"), _prov("l1", law="Ledger Act 1990")
    other = _prov("o1", law="Harbour Act 1970")
    general = _map(_prov("g1", sec="Section 3"), "P7-I1")
    inds = [get_indicator("P6-I2"), get_indicator("P7-I2")]

    def codes(maps):
        return [i.indicator_id for i, _s in absence.eligible_indicators(inds, maps, None, True)]
    sectoral = [_map(ledger, "P6-I2"), _map(ledger, "P7-I2")]
    assert codes([general, *sectoral]) == ["P6-I2"]
    assert codes([general, _map(shield, "P6-I2"), *sectoral]) == []
    assert codes(sectoral) == []                      # fallback: the Ledger Act is the main law
    short = [Retrieved(p, 0.5, "", []) for p in (other, ledger, shield)]
    got = absence.candidates(inds[0], short, [general, *sectoral], {}, {"ledger act 1990"}, 12)
    assert [r.provision.provision_id for r in got] == ["s1"]


def test_the_framework_law_is_read_from_the_runs_own_rows():
    a, b = _prov("a1"), _prov("b1", law="Ledger Act 1990")
    a2 = _prov("a2", sec="Section 27")
    maps = [_map(b, "P7-I1"), _map(a, "P7-I1"), _map(a2, "P7-I1"),
            _map(_prov("c1", law="Harbour Act 1970"), "P7-I1", ReviewStatus.QUARANTINED)]
    assert absence.framework_laws(maps) == ["data shield act 2001", "ledger act 1990"]
    assert absence.framework_laws([_map(b, "P6-I4")]) == ["ledger act 1990"]
    assert absence.framework_laws([]) == []


def test_a_quarantined_candidate_is_not_a_measure_but_is_mentioned():
    p1, p2 = _prov("p1"), _prov("p2", law="Ledger Act 1990")
    rows, _ = _find(_LLM(_yes()), [p1], [_map(p2, "P6-I1", ReviewStatus.QUARANTINED)])
    assert "1 low-confidence candidate(s)" in rows[0].notes


def test_lost_grading_calls_forbid_an_absence_statement():
    llm = _LLM(_yes())
    assert _find(llm, [_prov("p1")], gaps={"P6-I1": (1, 40)})[0] == [] and not llm.seen


def test_a_provision_read_as_imposing_the_measure_raises_a_warning_in_the_row():
    ban = _prov("p2", "Personal data shall not leave the country.", "Border Act 2005")
    llm = _LLM(lambda u: _yes(imposes_measure=True) if "Border Act" in u else _yes())
    rows, rep = _find(llm, [_prov("p1"), ban])
    assert rep.imposes == {"P6-I1": 1} and "CHECK: 1 other provision" in rows[0].notes


def test_calls_and_rows_are_bounded(monkeypatch):
    monkeypatch.setattr(settings, "absence_max_provisions", 5)
    monkeypatch.setattr(settings, "absence_max_rows", 2)
    provs = [_prov(f"p{i}", sec=f"Section {i}") for i in range(30)]
    rows, rep = _find(_LLM(_yes()), provs)
    assert rep.calls == 5 and len(rows) == 2


def test_candidates_go_deep_in_the_framework_laws_before_the_rest():
    sect = [_prov(f"x{i}", law=f"Sector Act {i}") for i in range(20)]
    shield = [_prov(f"s{i:02d}", sec=f"Section {i}") for i in range(12)]
    code = [_prov(f"c{i}", law="Conduct Code 2010", sec=f"Clause {i}") for i in range(6)]
    maps = [_map(shield[0], "P7-I1"), _map(shield[1], "P7-I1"), _map(code[0], "P7-I1")]
    short = [Retrieved(p, 0.5, "", []) for p in (*sect, *shield, *code)]
    got = [r.provision.provision_id
           for r in absence.candidates(get_indicator("P6-I3"), short, maps, {}, set(), 14)]
    assert got == [f"s{i:02d}" for i in range(8)] + ["c0", "c1", "c2", "c3"] + ["x0", "x1"]


def test_candidates_prefer_neighbours_and_spread_over_laws():
    long_act = [_prov(f"a{i}", law="Long Act 1999", sec=f"Section {i}") for i in range(10)]
    other = _prov("b1", law="Short Act 2003")
    transfer = _prov("t1")                                # accepted under 6.4, not shortlisted
    draft = _prov("x1", law="Data Shield (Amendment) Bill (Draft for public consultation)")
    short = [Retrieved(p, 0.5, "", []) for p in [draft, *long_act, other]]
    got = [r.provision.provision_id for r in absence.candidates(
        get_indicator("P6-I1"), short, [_map(transfer, "P6-I4")],
        {p.provision_id: p for p in [draft, *long_act, other, transfer]}, set(), 4)]
    assert got[:3] == ["t1", "a0", "b1"] and len(got) == 4 and "x1" not in got


def test_a_dead_provider_stops_the_step_and_invents_nothing():
    llm = _LLM(LLMTerminalError("gone", kind="model", hint=""))
    provs = [_prov(f"p{i}", sec=f"Section {i}") for i in range(9)]
    logs = []
    rows, rep = _find(llm, provs, log=logs.append)
    assert rows == [] and len(llm.seen) == 1 and rep.stopped and rep.incomplete == {"P6-I1"}
    assert any("[warn] absence step" in x for x in logs)


def test_the_offline_stand_in_never_cites_an_absence():
    llm = _LLM(_yes())
    llm.name = "mock"
    assert _find(llm, [_prov("p1")])[0] == [] and llm.seen == []


# ─────────────────────────── in the pipeline and its outputs ───────────────────────────
def _pipeline(monkeypatch, on: bool, **kw):
    monkeypatch.setattr(settings, "absence_findings", on)
    monkeypatch.setattr(settings, "result_cache_enabled", False)
    return orchestrator.run_pipeline(Economy.SG, [6], use_samples=True, ocr_provider="mock",
                                     llm_provider="mock", translation_enabled=False,
                                     log=lambda *_: None, **kw)


def test_the_switch_restores_the_old_output(monkeypatch):
    from backend.export.csv_export import csv_text
    from backend.export.json_export import build_payload
    on, off = _pipeline(monkeypatch, True), _pipeline(monkeypatch, False)
    assert all(m.finding is None for m in off.mappings)
    assert all("finding" not in m for m in build_payload(off)["mappings"])
    assert ABSENCE_NOTE_PREFIX not in csv_text(off.mappings)
    assert {m["finding"] for m in build_payload(on)["mappings"]} <= {"measure", "absence"}
    # the mock cites nothing, so the rows are the same ones; only what the empty ones say differs
    assert [(m.indicator_id, m.law_name) for m in on.mappings] == \
        [(m.indicator_id, m.law_name) for m in off.mappings]


def test_a_plain_row_keeps_the_fixed_wording_and_lists_what_was_examined():
    provs = [_prov("p1"), _prov("p2", law="Ledger Act 1990", doc="d2")]
    rows = orchestrator._no_evidence_placeholders("r", Economy.SG, get_indicators(6), [],
                                                  lambda _m: None, provs)
    absence.annotate_plain_rows(rows, [], provs, {}, with_score=True)
    m = rows[0]
    assert (m.law_name, m.verbatim_snippet) == ("No provision found", "No evidence found")
    assert m.finding == "absence" and m.raw_score == 0.0
    assert "2 documents examined" in m.notes and "Ledger Act 1990" in m.notes
    # nothing read → nothing can be said to be absent
    rows = orchestrator._no_evidence_placeholders("r", Economy.SG, get_indicators(6), [],
                                                  lambda _m: None, [])
    absence.annotate_plain_rows(rows, [], [], {}, with_score=True)
    assert rows[0].finding is None and rows[0].raw_score is None


def test_an_absence_row_in_the_fourteen_columns_and_the_comparisons():
    from backend.export import engine_compare
    from backend.export.csv_export import csv_text
    rows, _ = _find(_LLM(_yes()), [_prov("p1")])
    r = next(csv.DictReader(csv_text(rows).splitlines()))
    assert list(r) == SUBMISSION_COLUMNS
    assert r["Law Name"] == "Data Shield Act 2001" and r["Verbatim Snippet"] == TRANSFER
    assert is_absence_note(r["Notes"])
    assert engine_compare.exported(rows) == []            # stated, but not counted as evidence


def test_absence_rows_never_move_an_indicator_that_has_a_measure():
    from backend.pipeline.scoring import aggregate_indicator_scores as agg
    p = _prov("p1")
    gone = _map(p, "P7-I2", raw_score=1.0, finding="absence")
    there = _map(_prov("p2"), "P7-I2", raw_score=0.5, finding="measure")
    assert agg([gone])["P7-I2"]["score"] == 1.0 and agg([gone])["P7-I2"]["n_measures"] == 0
    out = agg([gone, there])["P7-I2"]
    assert out["score"] == 0.5 and out["n_measures"] == 1


def test_the_replay_tool_refuses_to_run_outside_its_hours():
    from tools.replay_absence import window_open
    assert [window_open(h) for h in (6, 7, 12, 17, 18, 23, 0)] == \
        [True, False, False, False, True, True, True]
