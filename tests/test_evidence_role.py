"""Core evidence and extended reference: the mark, its safety rules, the files and the moves."""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter

import pytest
from sqlalchemy import create_engine

from backend import evidence_role as er
from backend.config import settings
from backend.export import by_law_export, csv_export, export_csv
from backend.export.json_export import _mapping_payload, _summary
from backend.pipeline import grade_cache, mapping, role_step, screen
from backend.pipeline.scoring import aggregate_indicator_scores
from backend.providers.llm_base import LLMTerminalError
from backend.rdtii import get_indicators
from backend.schemas import SUBMISSION_COLUMNS, EvidenceMapping
from backend.storage import engine as eng_mod
from backend.storage import verdicts


def _m(n, conf=.7, **kw) -> EvidenceMapping:
    return EvidenceMapping(**{
        "mapping_id": f"m{n}", "run_id": "r", "economy": "SG", "pillar": 7,
        "indicator_id": "P7-I2", "law_name": "Cyber Act", "article_section": f"Section {n}",
        "verbatim_snippet": f"text of {n}", "source_url": "https://example.gov/a",
        "discovery_tag": "NEW", "confidence_score": conf, "review_status": "auto_accepted",
        "finding": "measure", "provision_id": f"d#{n}",
        "mapping_rationale": f"This Section requires {n}. Maps to P7-I2 because it is security.",
        **kw})


class _LLM:
    name, model_version = "local", "test-model"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def suggested_concurrency(self):
        return 1

    def complete_json(self, system, user):
        self.asked.append((system, user))
        got = self.answer(user) if callable(self.answer) else self.answer
        if isinstance(got, Exception):
            raise got
        return got


@pytest.fixture(autouse=True)
def _own_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "grading_cache_enabled", True)
    monkeypatch.setattr(grade_cache, "_dir", lambda: tmp_path)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{(tmp_path / 'v.db').as_posix()}", future=True)
    monkeypatch.setattr(eng_mod, "_engine", eng)
    monkeypatch.setattr(verdicts, "_ready", False)
    yield verdicts
    eng.dispose()


def _role(role, reason="Because."):
    return {"role": role, "reason": reason}


# ── the question ──
def test_one_call_per_law_and_indicator_and_nothing_else_changes():
    ms = [_m(1), _m(2), _m(3, law_name="Other Act"), _m(4, indicator_id="P7-I1"),
          _m(5, review_status="quarantined"), _m(6, finding="absence")]
    before = [(m.confidence_score, m.review_status, m.verbatim_snippet, m.notes) for m in ms]
    llm = _LLM({"1": _role("core"), "2": _role("reference")})
    role_step.mark_roles(ms, llm)
    assert len(llm.asked) == 3 and all(s == role_step.SYSTEM for s, _ in llm.asked)
    assert [m.evidence_role for m in ms] == ["core", "reference", "core", "core", None, None]
    assert ms[1].evidence_role_reason == "Because."
    assert [(m.confidence_score, m.review_status, m.verbatim_snippet, m.notes) for m in ms] == before


def test_a_big_law_is_split_and_each_part_sees_the_others():
    ms = [_m(n) for n in range(1, 46)]
    jobs = role_step.batches(ms[::-1])
    assert [len(b) for b, _ in jobs] == [20, 20, 5]
    assert [m.article_section for m in jobs[0][0]][:2] == ["Section 1", "Section 2"]
    text = role_step.user_prompt(*jobs[2])
    assert "- Section 1: text of 1" in text and "[5] Section 45" in text
    assert "ALSO_ACCEPTED" not in role_step.user_prompt([ms[0]])


def test_the_prompt_leaves_out_the_argument_for_the_row_and_names_no_country():
    assert "Maps to" not in role_step.user_prompt([_m(1)])
    names = re.compile(r"thai|malaysia|china|pipl|pdpa|india\b|australia|singapore|russia|cambodia|"
                       r"indonesia|mongolia|sri lanka|kazakh|panel", re.I)
    for p in range(1, 13):
        for ind in get_indicators(p):
            said = role_step.legal_test(ind) + role_step.GUIDANCE.get(ind.indicator_id, "")
            assert len(said) > 80 and not names.search(said), ind.indicator_id
    assert not names.search(role_step.SYSTEM)


def test_a_repeated_run_is_answered_from_the_cache():
    llm = _LLM({"1": _role("core")})
    role_step.mark_roles([_m(1)], llm)
    again = [_m(1)]
    rep = role_step.mark_roles(again, llm)
    assert len(llm.asked) == 1 and rep.cached == 1 and rep.asked == 0
    assert again[0].evidence_role == "core"


def test_off_for_the_mock_grader_and_by_the_switch(monkeypatch):
    llm = _LLM({})
    assert role_step.wanted(llm)
    monkeypatch.setattr(settings, "evidence_role_enabled", False)
    assert not role_step.wanted(llm)
    monkeypatch.setattr(settings, "evidence_role_enabled", True)
    llm.name = "mock"
    assert not role_step.wanted(llm)


# ── answers as they come ──
def test_a_cut_off_answer_counts_for_what_it_said():
    raw = ('{"1":{"role":"reference","reason":"A \\"form\\" only."},"2":{"role":"core","reason":"x"},'
           '"1":{"role":"core"},"3":{"role":"refer')
    ms = [_m(1), _m(2), _m(3)]
    rep = role_step.mark_roles(ms, _LLM({"_parse_error": True, "_raw": raw}))
    assert [m.evidence_role for m in ms] == ["reference", "core", "core"]
    assert ms[2].evidence_role_reason == role_step.NO_ANSWER and rep.unanswered == 1


def test_an_answer_keyed_by_article_number_is_understood():
    ms = [_m(41), _m(2), _m(43)]
    role_step.mark_roles(ms, _LLM({"2": _role("reference"), "41": _role("core"),
                                   "43": _role("reference")}))
    assert {m.article_section: m.evidence_role for m in ms} == {
        "Section 41": "core", "Section 2": "reference", "Section 43": "reference"}


def test_an_answer_that_counts_past_the_list_keeps_the_list_numbers():
    got = role_step.read_answer({str(n): "reference" for n in range(1, 60)}, [_m(41), _m(2)])
    assert set(got) == {0, 1}


@pytest.mark.parametrize("bad", [RuntimeError("lost"), LLMTerminalError("no key", kind="auth", hint=""),
                                 {}, {"_parse_error": True, "_raw": "sorry"}, {"1": {"role": "maybe"}}])
def test_a_failed_call_leaves_the_rows_core(bad):
    ms = [_m(1), _m(2)]
    rep = role_step.mark_roles(ms, _LLM(bad))
    assert [m.evidence_role for m in ms] == ["core", "core"] and rep.failed == 1
    assert ms[0].review_status.value == "auto_accepted" and ms[0].notes is None


# ── an indicator is never emptied ──
def test_all_reference_promotes_the_strongest_to_review():
    ms = [_m(1, .7), _m(2, .9), _m(3, .8, law_name="Other Act")]
    rep = role_step.mark_roles(ms, _LLM({"1": _role("reference"), "2": _role("reference")}))
    assert [m.evidence_role for m in ms] == ["reference", "core", "reference"]
    assert rep.promoted == [ms[1]] and ms[1].review_status.value == "pending_review"
    assert er.PROMOTED_NOTE in ms[1].notes and ms[1].confidence_score == .9
    er.promote(ms)
    assert ms[1].notes.count("EVIDENCE ROLE") == 1


def test_split_keeps_one_row_when_the_others_were_rejected():
    ms = [_m(1, evidence_role="core", review_status="rejected"),
          _m(2, .6, evidence_role="reference"), _m(3, .8, evidence_role="reference")]
    core, ref = er.split(ms)
    assert [m.mapping_id for m in core] == ["m1", "m3"] and [m.mapping_id for m in ref] == ["m2"]


# ── files and scores ──
def _rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_the_submission_holds_core_rows_and_the_rest_goes_beside_it(tmp_path):
    ms = [_m(1, evidence_role="core"), _m(2, evidence_role="reference", evidence_role_reason="A form.")]
    path = export_csv(ms, "r", tmp_path, out_stem="SG_P67_20261230-000000")
    got = _rows(path.read_text(encoding="utf-8-sig"))
    assert [r["Article / Section"] for r in got] == ["Section 1"] and list(got[0]) == SUBMISSION_COLUMNS
    beside = tmp_path / "ExtendedReference_SG-P67-20261230-000000.csv"
    other = _rows(beside.read_text(encoding="utf-8-sig"))
    assert list(other[0]) == SUBMISSION_COLUMNS + [csv_export.REASON_COLUMN]
    assert other[0][csv_export.REASON_COLUMN] == "A form."
    assert list(tmp_path.glob("*_P67_*.csv")) == [path]          # what the scoring tools look for
    assert len(_rows(by_law_export.by_law_text(ms))) == 1
    assert "Section 2" not in by_law_export.by_law_text(ms)
    ms[1].evidence_role = "core"
    export_csv(ms, "r", tmp_path, out_stem="SG_P67_20261230-000000")
    assert not beside.exists()


def test_rows_without_a_mark_are_exported_as_before(tmp_path):
    ms = [_m(1), _m(2)]
    assert len(_rows(csv_export.csv_text(ms))) == 2 and csv_export.reference_csv_text(ms) == ""
    assert "evidence_role" not in _mapping_payload(ms[0])
    assert "by_evidence_role" not in _summary(ms)


def test_the_json_carries_every_row_with_its_mark():
    m = _m(1, evidence_role="reference", evidence_role_reason="A form.")
    assert _mapping_payload(m)["evidence_role"] == "reference"
    assert _summary([m, _m(2, evidence_role="core")])["by_evidence_role"] == {"core": 1, "reference": 1}


def test_the_score_uses_core_rows_unless_none_was_scored():
    core = _m(1, indicator_id="P7-I5", evidence_role="core", raw_score=0)
    ref = _m(2, indicator_id="P7-I5", evidence_role="reference", raw_score=1)
    assert aggregate_indicator_scores([core, ref])["P7-I5"]["score"] == 0
    core.raw_score = None
    assert aggregate_indicator_scores([core, ref])["P7-I5"]["score"] == 1


# ── a reviewer's move ──
def test_a_move_survives_the_next_run_and_leaves_the_quote_decision_alone(store):
    first = _m(1, evidence_role="core")
    store.record(first, "accept", reviewer_id="u1")
    store.record(first, "reference", reviewer_id="u1")
    assert store.latest_for(first)["verdict"] == "accept"
    assert [r["verdict"] for r in store.list_verdicts(latest_only=False)] == ["accept"]
    later = [_m(1, run_id="r2", mapping_id="other", evidence_role="core"), _m(2, evidence_role="core")]
    got = er.with_reviewer_moves(later)
    assert [m.evidence_role for m in got] == ["reference", "core"]
    assert "Moved by a reviewer" in got[0].evidence_role_reason
    store.record(first, "core")
    assert er.with_reviewer_moves(later)[0].evidence_role == "core"


def test_rows_to_check_are_core_rows(store):
    from frontend import stored
    ms = [_m(1, review_status="pending_review"),
          _m(2, review_status="pending_review", evidence_role="reference")]
    assert [m.mapping_id for m in stored.queue(ms)] == ["m1"]
    store.record(ms[0], "reference")
    assert [m.mapping_id for m in stored.queue(er.with_reviewer_moves(ms))] == ["m1"]    # never emptied


# ── the tool and the earlier prompts ──
def test_the_tool_marks_a_stored_run_and_keeps_the_rest_of_it(tmp_path, monkeypatch, capsys):
    from tools import mark_evidence_role as tool
    from tools import measured_run as host
    run = {"run_id": "r", "economy": "SG", "pillars": [7], "started_at": "2026-12-30T00:00:00",
           "ocr_provider": "x", "llm_provider": "local", "model_version": "m"}
    src, out = tmp_path / "in", tmp_path / "out"
    src.mkdir()
    f = src / "SG_P67_20261230-000000.json"
    f.write_text(json.dumps({"run": run, "extra": 1, "mappings": [
        _mapping_payload(_m(1)), _mapping_payload(_m(2))]}), encoding="utf-8")

    class Guard:
        halted, sent, failed, retried = "", Counter(), Counter(), Counter()
    llm = _LLM({"1": _role("core"), "2": _role("reference")})
    monkeypatch.setattr(host, "window_open", lambda: True)
    monkeypatch.setattr(host, "isolate", lambda o: None)
    monkeypatch.setattr(host, "install_guard", lambda: (Guard, None))
    monkeypatch.setattr("backend.providers.get_llm_provider", lambda *a, **k: llm)
    assert tool.main([str(f), "--out", str(out)]) == 0
    assert "| P7-I2 | 2 | 1 | 1 | 1 | 1 |" in capsys.readouterr().out
    data = json.loads((out / f.name).read_text(encoding="utf-8"))
    assert data["extra"] == 1 and [m["evidence_role"] for m in data["mappings"]] == ["core", "reference"]
    assert len(_rows((out / "SG_P67_20261230-000000.csv").read_text(encoding="utf-8-sig"))) == 1
    with pytest.raises(SystemExit):
        tool.main([str(f), "--out", str(src)])
    Guard.halted = "connection"
    assert tool.main([str(f), "--out", str(tmp_path / "none")]) == host.EXIT_CONNECTION
    assert not list((tmp_path / "none").glob("*.csv"))
    monkeypatch.setattr(host, "window_open", lambda: False)
    assert tool.main([str(f), "--out", str(out)]) == host.EXIT_WINDOW


def test_the_step_is_counted_by_its_own_name():
    from pathlib import Path

    from tools import measured_run as host
    assert 'role_step.SYSTEM: "evidence role"' in Path(host.__file__).read_text(encoding="utf-8")
    assert role_step.SYSTEM not in (screen.SYSTEM, mapping.VERIFY_SYSTEM)
