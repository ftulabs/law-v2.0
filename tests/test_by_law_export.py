"""The by-law file folds rows and loses no article."""
from __future__ import annotations

import csv
import io

from backend.export.by_law_export import by_law_text
from backend.pipeline import screen
from backend.rdtii import get_indicators
from backend.rdtii.indicators_wide import INDICATORS_WIDE, INVERTED
from backend.rdtii.wide_elements import WIDE_ELEMENTS
from backend.schemas import EvidenceMapping


def _m(article, conf, **kw) -> EvidenceMapping:
    return EvidenceMapping(**{
        "mapping_id": f"m{article}{conf}", "run_id": "r", "economy": "SG", "pillar": 7,
        "indicator_id": "P7-I1", "law_name": "Data Act 2012", "article_section": article,
        "verbatim_snippet": f"text of {article}", "source_url": "https://example.gov/a",
        "discovery_tag": "NEW", "confidence_score": conf, "review_status": "pending_review",
        "finding": "measure", "provision_id": f"p{article}", "mapping_rationale": "", **kw})


def _rows(ms):
    return list(csv.DictReader(io.StringIO(by_law_text(ms))))


def test_one_row_per_law_and_indicator_with_every_article():
    got = _rows([_m("Section 11", .7), _m("Section 2", .9), _m("Section 2", .6),
                 _m("Section 3", .8, law_name="Another Act")])
    assert len(got) == 2
    assert got[0]["Article / Section"] == "Section 2; Section 11"
    assert got[0]["Verbatim Snippet"] == "text of Section 2" and got[0]["Provisions Cited"] == "2"
    assert "quote is from Section 2" in got[0]["Notes"]


def test_the_law_with_most_provisions_comes_first():
    got = _rows([_m("Section 1", .9, law_name="Passing mention"), _m("Section 1", .7), _m("Section 2", .7)])
    assert [r["Law Name"] for r in got] == ["Data Act 2012", "Passing mention"]


def test_an_absence_does_not_join_a_measure():
    assert len(_rows([_m("Section 1", .9), _m("Section 1", .9, finding="absence")])) == 2


def test_every_other_pillar_is_screened_for_its_own_indicators():
    for p in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12):
        inds = get_indicators(p)
        system, topics = screen.plan(inds)
        assert set(topics) == {i.indicator_id for i in inds}
        assert all(f"\n{i.indicator_id} {i.title}" in system for i in inds)
        assert "7.3" not in system and "personal data must" not in system
    assert screen.plan(get_indicators(6)) == (screen.SYSTEM, screen.TOPICS)


def test_a_three_part_code_survives_a_cut_off_answer():
    got = screen.whole({"_parse_error": True, "_raw": '{"1":["12.4.1","12.5"],"2":["12'})
    assert got == {"1": ["12.4.1", "12.5"]}


def test_quote_check_lists_cover_what_is_not_inverted():
    codes = {i.indicator_id for i in INDICATORS_WIDE}
    assert set(WIDE_ELEMENTS) == codes - INVERTED - {"5.3"}
    assert all(i.verify_elements == WIDE_ELEMENTS.get(i.indicator_id, []) for i in INDICATORS_WIDE)
