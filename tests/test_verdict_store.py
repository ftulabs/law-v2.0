"""Researchers' accept/reject decisions survive the next run, and only apply to the same claim."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from backend.storage import engine as eng_mod
from backend.storage import verdicts


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """A throwaway SQLite file, so nothing touches outputs/veritrade.db."""
    eng = create_engine(f"sqlite:///{(tmp_path / 'v.db').as_posix()}", future=True)
    monkeypatch.setattr(eng_mod, "_engine", eng)
    monkeypatch.setattr(verdicts, "_ready", False)
    yield verdicts
    eng.dispose()


def _row(run_id="run-aaaa", mapping_id="m1", **kw):
    base = dict(economy="CN", source_url="https://www.cac.gov.cn/2021-08/20/c_1631050028355286.htm",
                article_section="第十五条", indicator_id="P7-I1",
                verbatim_snippet="基于个人同意处理个人信息的，个人有权撤回其同意。",
                law_name="中华人民共和国个人信息保护法", run_id=run_id, mapping_id=mapping_id)
    base.update(kw)
    return SimpleNamespace(**base)


def test_verdict_survives_a_new_run_id(store):
    store.record(_row(run_id="run-monday"), "accept", reason="checked", reviewer_id="u1",
                 reviewer_name="Researcher")
    later = _row(run_id="run-tuesday", mapping_id="m-other")
    got = store.latest_for(later)
    assert got is not None and got["verdict"] == "accept"
    assert got["run_id"] == "run-monday"          # provenance kept, not used as the key


def test_same_row_same_key_regardless_of_url_spelling_and_whitespace():
    a = _row()
    b = _row(source_url="http://WWW.cac.gov.cn/2021-08/20/c_1631050028355286.htm/?utm_source=x#top",
             verbatim_snippet="  基于个人同意处理个人信息的，个人有权撤回其同意。\n",
             article_section=" 第十五条 ", economy=SimpleNamespace(value="cn"))
    assert verdicts.key_for(a) == verdicts.key_for(b)


def test_different_snippet_different_key(store):
    a = _row()
    b = _row(verbatim_snippet="基于个人同意处理个人信息的，个人有权撤回其同意")   # full stop dropped
    assert verdicts.key_for(a) != verdicts.key_for(b)
    store.record(a, "reject")
    assert store.latest_for(b) is None


def test_other_key_parts_matter():
    a = _row()
    assert verdicts.key_for(a) != verdicts.key_for(_row(indicator_id="P6-I4"))
    assert verdicts.key_for(a) != verdicts.key_for(_row(article_section="第十六条"))
    assert verdicts.key_for(a) != verdicts.key_for(_row(economy="MN"))
    assert verdicts.key_for(a) != verdicts.key_for(_row(source_url="https://flk.npc.gov.cn/x"))


def test_latest_wins_and_history_is_kept(store):
    store.record(_row(), "accept")
    store.record(_row(run_id="run-b"), "reject", reason="wrong version of the law")
    assert store.latest_for(_row())["verdict"] == "reject"
    assert [h["verdict"] for h in store.history(verdicts.key_for(_row()))] == ["reject", "accept"]


def test_list_filters_and_csv(store):
    store.record(_row(), "accept", reviewer_id="u1")
    store.record(_row(economy="MN", source_url="https://legalinfo.mn/law?lawId=523",
                      article_section="12 дугаар зүйл", verbatim_snippet="Мэдээллийг хадгална."),
                 "reject", reviewer_id="u2", reason="not a retention rule")
    store.record(_row(), "reject", reviewer_id="u1")          # changes CN's current verdict
    assert len(store.list_verdicts()) == 2                     # one current verdict per key
    assert len(store.list_verdicts(latest_only=False)) == 3
    assert [r["economy"] for r in store.list_verdicts(economy="mn")] == ["MN"]
    assert len(store.list_verdicts(verdict="reject")) == 2
    assert store.list_verdicts(verdict="accept") == []         # CN's accept was superseded
    assert len(store.list_verdicts(reviewer_id="u2")) == 1
    csv_text = store.export_csv(verdict="reject")
    lines = csv_text.strip().splitlines()
    assert lines[0].split(",")[:3] == ["decided_at", "economy", "law_name"]
    assert len(lines) == 3 and "not a retention rule" in csv_text


def test_rejects_unknown_verdict(store):
    with pytest.raises(ValueError):
        store.record(_row(), "maybe")
