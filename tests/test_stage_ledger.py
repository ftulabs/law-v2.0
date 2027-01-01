"""Stage ledger (tools/stage_ledger.py) and the gold-item loader (backend/eval/gold_items.py).

Every fixture here is INVENTED. The benchmark lives in a private repository and nothing from
it may enter this one, so the only test that touches it reads it at runtime and skips when it
is absent — and asserts shape, never content.
"""
from __future__ import annotations

import csv

import pytest

from backend.eval.gold_items import (GoldItem, GoldSourceUnavailable, load_gold_items,
                                     norm_indicator)
from tools import stage_ledger as sl


# ─────────────────────────── helpers ───────────────────────────
def _item(article="26", level="article", ind="P6-I4", names=("Data Shield Act 2001",),
          nums=(), urls=(), econ="XX", **kw) -> GoldItem:
    return GoldItem(item_id=kw.pop("item_id", "t1"), source="test", split="dev", economy=econ,
                    pillar=int(ind[1]), indicator_id=ind, level=level, law_names=list(names),
                    law_numbers=list(nums), urls=list(urls),
                    article=article if level == "article" else "", **kw)


def _row(ind="6.4", law="Data Shield Act 2001", section="Section 26", num="", url="", **kw):
    return sl._row(ind, law, num, section, url, **kw)


# ─────────────────────────── identity ───────────────────────────
def test_norm_indicator_forms():
    assert norm_indicator("6.1") == "P6-I1"
    assert norm_indicator("P7-I5") == "P7-I5"
    assert norm_indicator("p12.i3") == "P12-I3"
    assert norm_indicator("Pillar 6") is None


def test_indicator_codes_are_text_so_4_01_is_not_4_1():
    assert norm_indicator("4.01") == "P4-I01" != norm_indicator("4.1") == "P4-I1"
    assert norm_indicator("P4-I01") == "P4-I01"
    assert norm_indicator("12.01") == "P12-I01"
    assert norm_indicator("12.10") == "P12-I10"
    assert norm_indicator("12.4.1") == "P12-I4.1"


def test_a_framework_found_is_a_measure_on_every_inverted_indicator():
    from backend.eval.gold_items import finding_kind
    for ind in ("P4-I1", "P4-I2", "P4-I6", "P7-I1", "P8-I1", "P12-I9"):
        assert finding_kind(0.0, ind) == "measure", ind
        assert finding_kind(1.0, ind) == "absence", ind
    for ind in ("P4-I01", "P4-I9", "P6-I1", "P12-I01"):
        assert finding_kind(0.0, ind) == "absence", ind


def test_name_key_folds_thai_digits_and_buddhist_era_year():
    a = sl.name_key("พระราชบัญญัติทดสอบ พ.ศ. ๒๕๕๐")
    b = sl.name_key("Test Act B.E.2550 (พระราชบัญญัติทดสอบ พ.ศ. 2550)")
    assert a and a in b


def test_name_key_ignores_spacing_differences():
    assert sl.name_key("ТЕСТ МЭДЭЭЛЭЛ ХУУЛЬ") == sl.name_key("ТЕСТ МЭДЭЭЛЭЛХУУЛЬ")


def test_number_keys():
    assert sl._num_keys(["Federal Law of 01.02.2003 № 77-ФЗ"]) >= {"77-FZ"}
    assert "77-FZ" in sl._num_keys(["77-FZ"])
    assert sl._num_keys(["71"]) == set()                       # bare integer: not an identity
    assert sl._num_keys([], ["Order 2020-07-01 and 1/2/2020"]) == set()   # dates are not numbers
    assert "9/ABC.01/2021" in sl._num_keys(["9/ABC.01/2021"])


def test_same_law_routes():
    k = sl.gold_key(_item(names=["Federal Law No. 77-FZ On Testing"],
                          urls=["https://portal.example/doc?id=123456"]))
    assert sl.same_law(k, _row(law="О тестировании", num="№ 77-ФЗ")) == "number"
    assert sl.same_law(k, _row(law="Другой закон", url="https://portal.example/doc/123456")) \
        == "url"
    assert sl.same_law(k, _row(law="Other Act", num="№ 78-ФЗ")) == ""


def test_bare_number_alone_never_links_two_laws():
    k = sl.gold_key(_item(names=["Regulation No.71 on Things 2019"], nums=["71"]))
    assert sl.same_law(k, _row(law="Peraturan Lain", num="71")) == ""


@pytest.mark.parametrize("ours", ["Section 26", "s 26", "§26", "Article 26(1)", "第二十六条",
                                  "มาตรา ๒๖", "Pasal 26", "26 дугаар зүйл"])
def test_article_variants_cover_the_cited_article(ours):
    k = sl.gold_key(_item(article="26"))
    assert sl._covers(k, sl.section_key(ours))


@pytest.mark.parametrize("ours", ["Section 26A", "Section 260", "Part 26", "Section 2"])
def test_article_non_matches(ours):
    k = sl.gold_key(_item(article="26"))
    assert not sl._covers(k, sl.section_key(ours))


def test_clause_citation_is_covered_by_its_article():
    k = sl.gold_key(_item(article="12.7"))
    assert sl._covers(k, sl.section_key("12 дугаар зүйл"))


# ─────────────────────────── output side ───────────────────────────
def test_classify_output_hit_wrong_graded_missing():
    k = sl.gold_key(_item())
    assert sl.classify_output(k, [_row()], [])[1] == "hit"
    out = sl.classify_output(k, [_row(ind="7.1")], [])
    assert out[0] == "wrong_indicator" and "P7-I1" in out[2]
    q = _row(status="quarantined", rank=7, confidence=0.4)
    out = sl.classify_output(k, [], [q])
    assert out[:2] == ("missing", "graded_away") and "rank 7" in out[2]
    assert sl.classify_output(k, [_row(section="Section 27")], [])[:2] == ("missing", None)


def test_law_level_item_ignores_article():
    k = sl.gold_key(_item(level="law"))
    assert sl.classify_output(k, [_row(section="Section 99")], [])[1] == "hit"


# ─────────────────────────── corpus side ───────────────────────────
def _law(law_id, title, state=None, error=""):
    d = sl._ident([title])
    d.update(law_id=law_id, title=title, state=state, error=error)
    return d


def _view(state="split", sections=("25", "26"), shortlist=None):
    return sl.CorpusView(laws=[_law("L1", "Data Shield Act 2001", state, "HTTP 404")],
                         sections={"L1": list(sections)} if state == "split" else {},
                         shortlist=shortlist, k={"P6-I4": 40}, n_provisions=500)


def test_corpus_ladder_top_down():
    k = sl.gold_key(_item())
    other = sl.CorpusView(laws=[_law("L9", "Unrelated Matters Act")], sections={})
    assert sl.classify_corpus(k, other)[0] == "not_catalogued"
    assert sl.classify_corpus(k, _view(state=None))[0] == sl.UNFETCHED
    st, ev, _ = sl.classify_corpus(k, _view(state="failed"))
    assert st == "fetch_failed" and "404" in ev
    assert sl.classify_corpus(k, _view(state="shell"))[0] == "not_split"
    assert sl.classify_corpus(k, _view(sections=("25", "27")))[0] == "not_split"
    assert sl.classify_corpus(k, _view())[0] == sl.UNRANKED
    sl_miss = {"P6-I4": {"L1": [(3, "25")]}}
    assert sl.classify_corpus(k, _view(shortlist=sl_miss))[0] == "not_shortlisted"
    sl_hit = {"P6-I4": {"L1": [(3, "25"), (11, "26")]}}
    st, ev, ids = sl.classify_corpus(k, _view(shortlist=sl_hit))
    assert st == "graded_away" and "rank 11" in ev and ids == ["L1"]


def test_linkage_ids_count_as_a_catalogue_match():
    k = sl.gold_key(_item(names=["Completely Different Wording"]))
    v = _view()
    v.linked = {"Completely Different Wording": {"L1"}}
    assert sl.classify_corpus(k, v, ["Completely Different Wording"])[0] == sl.UNRANKED


def test_dotted_clause_needs_its_label_in_a_parent_provisions_text():
    """First real run (MY): a code of practice cut at PART level, whose only provision keyed
    "3" was a table-of-contents line. Clause 3.1 must not count as present through it."""
    k = sl.gold_key(_item(article="3.1"))
    toc = frozenset()                                    # "3. Data Correction Request Form"
    v = sl.CorpusView(laws=[_law("L1", "Data Shield Act 2001", "split")],
                      sections={"L1": ["3", None]},
                      clauses={"L1": [toc, frozenset({"3.1", "3.2"})]}, n_provisions=2)
    st, ev, _ = sl.classify_corpus(k, v)
    assert st == "not_split" and "not split at clause level" in ev
    # the same parent WITH the clause in its text covers it (the scorecard's parent rule)
    v.clauses = {"L1": [frozenset({"3.1"}), frozenset()]}
    assert sl.classify_corpus(k, v)[0] == sl.UNRANKED
    # an exact key or a child of the cited clause needs no text check
    assert sl._covers_clause(k, "3.1", frozenset()) and sl._covers_clause(k, "3.1.2", frozenset())
    # undotted citations keep the old rule (a section "26" covers "26(1)")
    k26 = sl.gold_key(_item(article="26(1)"))
    assert sl._covers_clause(k26, "26", frozenset())
    # shortlist entries carry the labels too; a 2-tuple keeps the old behaviour
    v.clauses = {"L1": [toc, frozenset({"3.1"})]}
    v.sections = {"L1": ["3", "3.1"]}
    v.shortlist, v.k = {"P6-I4": {"L1": [(1, "3", toc)]}}, {"P6-I4": 40}
    assert sl.classify_corpus(k, v)[0] == "not_shortlisted"
    v.shortlist = {"P6-I4": {"L1": [(1, "3", toc), (9, "3.1", frozenset())]}}
    assert sl.classify_corpus(k, v)[0] == "graded_away"
    assert sl._best_rank(k, v.shortlist["P6-I4"], ["L1"]) == 9


def test_clause_labels():
    got = sl.clause_labels("3. Data Correction Request Form\n3.1 Upon registration\n 4.10 x")
    assert got == frozenset({"3.1", "4.10"})


def test_a_copy_set_aside_by_the_selector_is_credited_to_its_own_law(monkeypatch):
    """@v2 ranks one copy; the law that holds the other copy is reached at that rank, under
    its own article number."""
    from backend.corpus import select as l4
    from backend.schemas import Economy, Provision

    def prov(pid, doc, sec):
        return Provision(provision_id=pid, doc_id=doc, economy=Economy.SG, law_name=doc,
                         article_section=sec, verbatim_snippet="x", source_url="")
    provs = [prov("a", "v-act", "Section 26"), prov("b", "v-reprint", "Clause 4.1")]
    monkeypatch.setattr(l4, "select_economy", lambda *a, **k: {
        "k": 40, "candidates": {"P6-I4": [l4.Candidate("a", 3, 0.9)]}, "aliases": {"b": "a"}})
    out, ks = sl.compute_shortlist("SG", provs, {"v-act": "ACT", "v-reprint": "REPRINT"},
                                   {"P6-I4"})
    assert ks == {"P6-I4": 40}
    assert [(e[0], e[1]) for e in out["P6-I4"]["ACT"]] == [(3, "26")]
    assert [(e[0], e[1]) for e in out["P6-I4"]["REPRINT"]] == [(3, "4.1")]


@pytest.mark.parametrize("ours", ["Second Schedule, paragraph 5", "Appendix 5", "Jadual 5",
                                  "Lampiran 5, clause 5.1", "Bahagian 5", "Bab 5", "หมวด ๕",
                                  "Annex A, paragraph 5", "(passage 5 of 7)", "13th Schedule 5"])
def test_an_annex_or_part_number_is_not_a_section_number(ours):
    assert sl.section_key(ours) is None


@pytest.mark.parametrize("ours, key", [("Clause 5.1 (Bahagian 1)", "5.1"), ("Section 5", "5"),
                                       ("Section 47 (part 1 of 3)", "47"), ("Clause 5.10", "5.10"),
                                       ("Schedule 1, APP 8", "app8"), ("Particulars 5", "5")])
def test_section_numbers_still_read(ours, key):
    assert sl.section_key(ours) == key


def test_a_head_clause_citation_is_the_parent_of_its_clauses():
    k = sl.gold_key(_item(article="5.0"))
    assert k["section"] == "5"
    assert all(sl._covers_clause(k, s, frozenset()) for s in ("5", "5.1", "5.2.3"))
    assert not sl._covers_clause(k, "50", frozenset()) and not sl._covers_clause(k, "15.1", None)


def test_catalogue_act_number_comes_from_the_number_field_only():
    """'List of Compound Cases Under the ... Act 2010 (Act 709)' is not Act 709."""
    k = sl.gold_key(_item(names=["Personal Data Protection Act (Act 709) 2010"]))
    lst = sl.catalogue_ident({"law_id": "X", "title": "List of Compound Cases Under the "
                              "Personal Data Protection Act 2010 (Act 709)"}, {}, "MY")
    act = sl.catalogue_ident({"law_id": "A", "title": "PERSONAL DATA PROTECTION ACT 2010",
                              "law_number": "709"}, {"state": "split"}, "MY")
    assert sl.same_law(k, lst) == "" and sl.same_law(k, act) != ""
    assert act["state"] == "split" and lst["act_nos"] == set()


def test_corpus_reach_is_asked_of_every_item_and_reach_table():
    k = sl.gold_key(_item())
    v = sl.CorpusView(laws=[_law("L1", "Data Shield Act 2001", "split")],
                      sections={"L1": ["26"]}, shortlist={"P6-I4": {"L1": [(7, "26")]}},
                      k={"P6-I4": 40}, n_provisions=500)
    v.extra["2x"] = ({"P6-I4": {"L1": [(5, "26")]}}, {"P6-I4": 80})
    v.extra["rundocs"] = ({"P6-I4": {}}, {"P6-I4": 40})
    r = sl.corpus_reach(k, v, ["Data Shield Act 2001"])
    assert r == {"corpus_stage": "shortlisted", "corpus_evidence": r["corpus_evidence"],
                 "rank_1x": 7, "rank_2x": 5, "rank_rundocs": None}
    rows = sl.ledger_rows([_item()], runs={}, corpus={"XX": v},
                          run_data={"XX": ([_row()], [], [sl._ident(["Data Shield Act 2001"])])})
    assert rows[0]["stage"] == "hit" and rows[0]["corpus_stage"] == "shortlisted"
    md = sl.reach_table(rows, {"XX": v})
    assert "| XX | 1 | 1 | 1 | 1 | 1 (k=40) | 1 (k=80) | 0 (k=40) |" in md
    assert sl.run_doc_law_ids(v, [sl._ident(["Data Shield Act 2001"])]) == {"L1"}


def test_disagreeing_act_numbers_veto_a_name_match():
    fsa = sl.catalogue_ident({"law_id": "F", "title": "FINANCIAL SERVICES ACT 2013",
                              "law_number": "758"}, {}, "MY")
    ifsa = sl._ident(["ISLAMIC FINANCIAL SERVICES ACT 2013"], ["759"])
    assert sl.same_law(ifsa, fsa) == ""
    assert sl.same_law(sl._ident(["FINANCIAL SERVICES ACT 2013"], ["758"]), fsa) != ""


def test_series_number_needs_agreeing_instrument_kinds():
    circ = sl._ident(["Circular Of Personal Data Protection Commissioner No. 1/2025"])
    paper = sl._ident(["Public Consultation Paper No. 1/2025 Data Protection Impact Assessment"])
    assert sl.same_law(circ, paper) == ""


def test_run_doc_maps_to_a_catalogue_law_whose_upload_path_moved():
    doc = sl._ident(["Personal Data Protection Standard 2015"], [],
                    ["https://www.pdp.gov.my/ppdpv1/wp-content/uploads/2024/07/LatestStandard.pdf"])
    cat = sl.catalogue_ident({"law_id": "S", "title": "Standard Perlindungan Data Peribadi 2015",
                              "source_url": "https://www.pdp.gov.my/wp-content/uploads/2024/07/"
                                            "LatestStandard.pdf"}, {"state": "split"}, "MY")
    short = sl.catalogue_ident({"law_id": "X", "title": "Other",
                                "source_url": "https://www.pdp.gov.my/a/A1.pdf"}, {}, "MY")
    v = sl.CorpusView(laws=[cat, short], sections={})
    assert sl.run_doc_law_ids(v, [doc]) == {"S"}
    # a short generic file name is never enough
    d2 = sl._ident(["Something"], [], ["https://www.pdp.gov.my/b/A1.pdf"])
    assert sl.run_doc_law_ids(v, [d2]) == set()


# ─────────────────────────── ledger + summary ───────────────────────────
def test_no_corpus_is_unknown_never_guessed_and_run_side_is_recorded():
    items = [_item(item_id="a"), _item(item_id="b", names=["Never Seen Act"], article="5")]
    docs = [sl._ident(["Data Shield Act 2001"])]
    rows = sl.ledger_rows(items, runs={}, corpus={"XX": None},
                          run_data={"XX": ([], [], docs)})
    assert [r["stage"] for r in rows] == [sl.UNKNOWN, sl.UNKNOWN]
    assert [r["run_side"] for r in rows] == ["law_in_run_docs", "law_not_in_run_docs"]
    assert all(r["output_stage"] == "missing" for r in rows)


def test_output_stage_wins_over_corpus():
    rows = sl.ledger_rows([_item()], runs={}, corpus={"XX": _view(state="failed")},
                          run_data={"XX": ([_row()], [], None)})
    assert rows[0]["stage"] == "hit" and rows[0]["basis"] == "output"


def test_summary_counts_and_markdown():
    rows = [{"economy": "XX", "indicator": "P6-I4", "stage": "hit", "run_side": ""},
            {"economy": "XX", "indicator": "P6-I4", "stage": sl.UNKNOWN,
             "run_side": "law_not_in_run_docs"},
            {"economy": "YY", "indicator": "P7-I1", "stage": "not_split", "run_side": ""}]
    s = sl.summarise(rows)
    tot = next(x for x in s if x["economy"] == "ALL")
    assert tot["n"] == 3 and tot["hit"] == 1 and tot["unk_not_in_docs"] == 1
    md = sl.render_markdown(s)
    assert "| **ALL** | **ALL** | **3** |" in md and "not_split" in md


def test_find_runs_picks_newest_timestamp(tmp_path):
    for ts in ("20260101-000000", "20260301-000000"):
        (tmp_path / f"XX_P67_{ts}.csv").write_text("x", encoding="utf-8")
    (tmp_path / "XX_P67_20260301-000000.json").write_text("{}", encoding="utf-8")
    runs = sl.find_runs(["XX", "ZZ"], [str(tmp_path)])
    assert runs["XX"][0].endswith("20260301-000000.csv") and runs["XX"][1]
    assert "ZZ" not in runs


# ─────────────────────────── benchmark loader ───────────────────────────
_ITEM_COLS = ["item_id", "split", "iso3", "pillar", "indicator_id", "finding", "gold_score",
              "law_name", "law_name_en", "law_name_native", "law_number", "gold_urls",
              "url_scope", "article"]


def _write(path, cols, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def fake_bench(tmp_path):
    base = dict(split="dev", iso3="SGP", pillar="6", indicator_id="6.4", finding="restriction",
                gold_score="1.0", law_name="Data Shield Act 2001", law_name_en="Data Shield Act 2001",
                law_name_native="", law_number="", gold_urls="https://law.example/act/42",
                url_scope="law", article="26(1)")
    rows = [dict(base, item_id="i1"),
            dict(base, item_id="i2", article="", url_scope="cell",
                 gold_urls="https://cell.example/page"),
            dict(base, item_id="i3", split="pool", pillar="8", indicator_id="8.1"),
            dict(base, item_id="i4", iso3="ZZZ", finding="no_restriction")]
    _write(tmp_path / "items.csv", _ITEM_COLS, rows)
    _write(tmp_path / "law_aliases.csv", ["iso3", "law_name_en", "law_name_native", "law_number"],
           [{"iso3": "SGP", "law_name_en": "Data Shield Act 2001",
             "law_name_native": "Akta Perisai Data 2001", "law_number": "Act 42"}])
    return tmp_path


def test_benchmark_loader_filters_and_shapes(fake_bench):
    items = load_gold_items("benchmark", directory=fake_bench, splits=["dev"],
                            economies=["SG"], pillars=[6])
    assert [i.item_id for i in items] == ["i1", "i2"]
    a, b = items
    assert (a.economy, a.indicator_id, a.level, a.article) == ("SG", "P6-I4", "article", "26(1)")
    assert b.level == "law"
    assert "Akta Perisai Data 2001" in a.law_names and "Act 42" in a.law_numbers
    # a cell-scoped URL is not an identity; the law-scoped one is pooled onto the sibling item
    assert "https://cell.example/page" not in b.urls
    assert "https://law.example/act/42" in b.urls
    allx = load_gold_items("benchmark", directory=fake_bench)
    assert {i.economy for i in allx} == {"SG", "ZZZ"}
    assert next(i for i in allx if i.item_id == "i4").contested


def test_benchmark_missing_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setenv("VERITRADE_BENCHMARK_DIR", str(tmp_path / "nowhere"))
    with pytest.raises(GoldSourceUnavailable, match="items.csv"):
        load_gold_items("benchmark")
    with pytest.raises(ValueError):
        load_gold_items("elsewhere")


def test_real_benchmark_shape_if_present():
    """Reads the private benchmark at runtime; skipped where it is not cloned."""
    try:
        items = load_gold_items("benchmark", splits=["dev"], pillars=[6, 7])
    except GoldSourceUnavailable as exc:
        pytest.skip(str(exc))
    assert items
    assert all(i.split == "dev" and i.pillar in (6, 7) for i in items)
    assert all(norm_indicator(i.indicator_id) == i.indicator_id for i in items)
    assert all(i.level in ("article", "law") for i in items)


def test_panel_items_mirror_the_scorecard_key():
    """The ledger's output-side numbers must reproduce provision_scorecard's on the same run:
    the article-level panel items are exactly its key_provisions, in order."""
    from backend.eval.ground_truth import DATABASE_XLSX
    from backend.config import ROOT
    if not (ROOT / DATABASE_XLSX).exists():
        pytest.skip("panel workbook not present")
    from tools.provision_scorecard import key_provisions
    for econ in ("SG", "MY"):
        keys = key_provisions(econ)
        items = [i for i in load_gold_items("panel", economies=[econ]) if i.level == "article"]
        assert [(k["indicator"], k["section"]) for k in keys] == \
               [(i.indicator_id, sl.gold_key(i)["section"]) for i in items]


# ─────────────────────────── absence items ───────────────────────────
def _abs(**kw):
    return _item(ind="P6-I1", kind="absence", **kw)


def test_an_absence_item_is_met_only_by_an_absence_statement():
    k = sl.gold_key(_abs())
    cite = _row(ind="6.1", finding="absence")
    assert sl.classify_output(k, [cite], [])[1] == "absence_hit"
    other = _row(ind="6.1", finding="absence", section="Section 9")
    out = sl.classify_output(k, [other], [])
    assert out[1] == "absence_stated_other_evidence" and "1 from this law" in out[2]
    bare = _row(ind="6.1", law="No provision found", section="N/A", finding="bare_absence")
    assert sl.classify_output(k, [bare], [])[1] == "absence_stated_bare"
    # the cited article filed AS the measure is the wrong answer, not a hit
    out = sl.classify_output(k, [_row(ind="6.1")], [])
    assert out[1] == "absence_missed" and "this very provision" in out[2]
    assert sl.classify_output(k, [_row(ind="6.4")], [])[1] == "absence_missed"


def test_an_absence_row_never_hits_a_measure_item():
    k = sl.gold_key(_item())
    out = sl.classify_output(k, [_row(finding="absence")], [])
    assert out[1] == "graded_away" and "ABSENCE" in out[2]
    # nor does citing the law elsewhere as an absence make it "filed under the wrong indicator"
    assert sl.classify_output(k, [_row(ind="7.1", finding="absence")], [])[1] is None


def test_quarantined_under_its_own_indicator_beats_accepted_under_another():
    k = sl.gold_key(_item())
    q = _row(status="quarantined", rank=3, confidence=0.45)
    out = sl.classify_output(k, [_row(ind="7.1")], [q])
    assert out[1] == "graded_away" and "P7-I1" in out[2]


def test_csv_rows_say_what_they_state(tmp_path):
    p = tmp_path / "SG_P67_20260101-000000.csv"
    cols = ["Indicator ID", "Law Name", "Article / Section", "Notes"]
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows([["6.4", "Data Shield Act 2001", "Section 26", ""],
                     ["6.1", "Data Shield Act 2001", "Section 26", "ABSENCE FINDING: cited to"],
                     ["6.2", "No provision found", "N/A", ""],
                     ["6.3", "Not assessed", "N/A", "Grading incomplete"]])
    assert [(r["indicator"], r["finding"]) for r in sl.rows_from_csv(str(p))] == \
        [("P6-I4", "measure"), ("P6-I1", "absence"), ("P6-I2", "bare_absence")]


def test_kind_table_and_guard():
    items = [_item(item_id="a"), _abs(item_id="b"), _item(item_id="c", ind="P7-I1", level="law")]
    data = {"XX": ([_row(), _row(ind="6.1", finding="absence"),
                    _row(ind="7.1", law="No provision found", finding="bare_absence")], [], [])}
    rows = sl.ledger_rows(items, runs={}, corpus={"XX": None}, run_data=data)
    assert [r["stage"] for r in rows] == ["hit", "absence_hit", "wrong_indicator"]
    assert "| **ALL** | **2** | **1** |" in sl.kind_table(rows)
    assert sl.kind_table(rows).endswith("| **3** | **2** |")
    g = sl.absence_guard(items, data)
    assert g["measure"]["stated"] == [("XX", "P7-I1")] and g["absence"]["pairs"] == 1
    # no run: an absence we never had the chance to state is unknown, not missed
    rows = sl.ledger_rows([_abs()], runs={}, corpus={"XX": None})
    assert rows[0]["stage"] == sl.UNKNOWN


def test_the_score_decides_the_kind_and_inverted_indicators_flip():
    from backend.eval.gold_items import finding_kind
    assert finding_kind(0.0, "P6-I1") == "absence" and finding_kind(0.5, "P6-I1") == "measure"
    assert finding_kind(0.0, "P7-I2") == "measure" and finding_kind(1.0, "P7-I2") == "absence"
    assert finding_kind(1.0, "P99-I1", inverted=True) == "absence"       # the source's own flag
    # wording never overrules a score, and stands in only when there is none
    assert finding_kind(1.0, "P6-I1", says_absent=True) == "measure"
    assert finding_kind(None, "P6-I1", says_absent=True) == "absence"


def test_benchmark_rows_get_their_kind(tmp_path):
    cols = ["item_id", "split", "iso3", "pillar", "indicator_id", "finding", "gold_score",
            "inverted", "law_name", "article"]
    base = dict(split="dev", iso3="SGP", pillar="6", indicator_id="6.1", inverted="False",
                law_name="Data Shield Act 2001", article="26")
    with open(tmp_path / "items.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows([dict(base, item_id="1", finding="no_restriction", gold_score="0.0"),
                     dict(base, item_id="2", finding="restriction", gold_score="0.5"),
                     dict(base, item_id="3", finding="no_restriction", gold_score="0.0",
                          pillar="7", indicator_id="7.2", inverted="True")])
    got = load_gold_items("benchmark", directory=tmp_path)
    assert [i.kind for i in got] == ["absence", "measure", "measure"]


def test_panel_absence_statements_are_items(monkeypatch):
    from backend.eval import ground_truth as gt
    row = lambda **kw: gt.LabelRow(economy="SG", pillar=6, coverage="Horizontal",  # noqa: E731
                                   laws=["Data Shield Act 2001"], **kw)
    monkeypatch.setattr(gt, "load_labels", lambda: [
        row(indicator_id="P6-I3", raw_score=0.0, kind="absence", impact="There is no such duty."),
        row(indicator_id="P6-I4", raw_score=1.0, kind="provision", sections=["26"])])
    got = load_gold_items("panel")
    assert [(i.indicator_id, i.kind, i.level) for i in got] == \
        [("P6-I3", "absence", "law"), ("P6-I4", "measure", "article")]


def test_an_amending_law_is_found_in_the_consolidated_text(monkeypatch):
    monkeypatch.setattr(sl, "_consolidated", lambda: ({
        "economy": "MY", "amending_law": "Testing (Amendment) Act 2024", "principal_law": "Testing Act 2010",
        "principal_number": "", "article": "12B"},))
    it = _item(names=["Testing (Amendment) Act 2024"], article="9")
    it.economy = "MY"
    k = sl.gold_key(it)
    assert sl.same_law(k, sl._ident(["Testing Act 2010"])) == "consolidated"
    assert k["section"] == "12b"
    assert not sl.same_law(k, sl._ident(["Other Act 2010"]))


def test_a_renumbered_article_is_scored_at_its_present_number_only(monkeypatch):
    monkeypatch.setattr(sl, "_renumbered", lambda: ({
        "economy": "CN", "law": "测试法", "old_article": "37", "new_article": "39"},))
    it = _item(names=["Testing Law《测试法》"], article="37")
    assert sl.gold_key(it)["section"] == "37"            # another economy: untouched
    it.economy = "CN"
    assert sl.gold_key(it)["section"] == "39"
    it.article = "38"
    assert sl.gold_key(it)["section"] == "38"
