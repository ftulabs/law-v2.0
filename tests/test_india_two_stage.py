"""India Code's two-stage discovery, and the unit mismatch that made it look like it worked.

A pillar-6 run reported "18 documents -> 18 provisions" and mapped exactly one. Both numbers
were true and neither was an error, which is why nothing caught it: India Code publishes each
SECTION as its own record, so a "document" there is a provision, and `discovery_max_docs`
bought India eighteen provisions where it buys Singapore eighteen statutes.

Fixtures are shaped like real API responses. The suite stays offline; a portal changing its
schema shows up as a deliberate edit here rather than as a live run that quietly returns a
corpus of dairy-board and bonded-labour law.
"""
import collections

import pytest

from backend.pipeline import adapter_india as A
from backend.pipeline import discovery as D
from backend.schemas import DiscoveredDoc, DiscoveryTag, DocFormat, Economy


def _item(act, sec, heading, *, collection="SECTION", state="CENTRAL", body="Some text.",
          repealed="false"):
    return {
        "handle": f"123456789/{act[:3]}{sec}",
        "name": heading,
        "metadata": {
            "dc.identifier.collection": [{"value": collection}],
            "dc.identifier.section_number": [{"value": sec}],
            "dc.identifier.state_name": [{"value": state}],
            "dc.identifier.act_repealed": [{"value": repealed}],
            "dc.identifier.act_name": [{"value": act}],
            "dc.identifier.section_page_note": [{"value": body}],
        },
    }


def _wrap(items, total=None):
    return {"_embedded": {"searchResult": {
        "page": {"totalElements": total if total is not None else len(items)},
        "_embedded": {"objects": [{"_embedded": {"indexableObject": i}} for i in items]}}}}


# ── stage 1: a phrase must be sent as a phrase ────────────────────────────────────────────

@pytest.mark.parametrize("raw, expect", [
    ("cross-border transfer of personal data", '"cross-border transfer of personal data"'),
    ('"personal data" AND "outside India"', '"personal data" AND "outside India"'),
    ("cybersecurity", "cybersecurity"),
    ('dc.identifier.act_name:"X"', 'dc.identifier.act_name:"X"'),
])
def test_a_bare_query_is_quoted_and_a_structured_one_is_left_alone(raw, expect):
    """Unquoted, this engine matches a bag of words: `cross-border transfer of personal data`
    returns 71 items led by the Commercial Courts Act and the Andaman & Nicobar Police Manual.
    Quoted, the same idea returns the DPDP Act."""
    assert A.as_phrase(raw) == expect


def test_a_common_phrase_counts_for_less_than_a_rare_one():
    """`"transfer of personal data"` matches 4 items and every one is the DPDP Act;
    `"retain" AND "period" AND "records"` matches 2,709 and names eleven Acts, mostly tenancy
    and benami-property law. Without IDF the second outvotes the first."""
    assert A.phrase_weight(4) > A.phrase_weight(2709)
    assert 0.2 < A.phrase_weight(2709) < A.phrase_weight(4) <= 1.0


def test_stage_one_tallies_acts_and_ignores_state_and_repealed_records(monkeypatch):
    items = [_item("DPDP Act, 2023", "16", "Processing outside India"),
             _item("DPDP Act, 2023", "17", "Exemptions"),
             _item("IT Act, 2000", "43A", "Security practices"),
             _item("Kerala Act", "1", "x", state="KERALA"),
             _item("Dead Act", "1", "x", repealed="true"),
             _item("DPDP Act, 2023", "0", "cover", collection="ACT")]
    monkeypatch.setattr(A, "_get", lambda *a, **k: _wrap(items, total=90))
    total, acts = A.phrase_acts(None, '"personal data"')
    assert total == 90
    assert acts == collections.Counter({"DPDP Act, 2023": 2, "IT Act, 2000": 1})


# ── stage 2: the whole Act, not the sections that happen to contain the phrase ─────────────

def test_stage_two_pages_until_the_act_is_exhausted(monkeypatch):
    """DSpace caps a page at 100 objects however large `size` is. The Information Technology
    Act 2000 has 125 sections across three pages; a single-page assumption loses 71 of them
    and raises nothing."""
    pages = [[_item("IT Act, 2000", str(n), f"s{n}") for n in range(0, 100)],
             [_item("IT Act, 2000", str(n), f"s{n}") for n in range(100, 125)],
             []]
    calls = []

    def fake_get(_client, _path, **params):
        calls.append(params.get("page"))
        page = params.get("page", 0)
        return _wrap(pages[page] if page < len(pages) else [], total=125)

    monkeypatch.setattr(A, "_get", fake_get)
    out = A.act_sections(None, "IT Act, 2000")
    assert len(out) == 125
    assert calls[:2] == [0, 1]


def test_stage_two_rejects_a_longer_act_whose_name_merely_contains_the_query(monkeypatch):
    """`dc.identifier.act_name:"…"` is a phrase match, so a longer title can come back with it."""
    items = [_item("IT Act, 2000", "1", "a"),
             _item("IT Act, 2000 (Amendment) Act, 2008", "1", "b")]
    monkeypatch.setattr(A, "_get", lambda *a, **k: _wrap(items))
    out = A.act_sections(None, "IT Act, 2000")
    assert [A.act_name(i) for i in out] == ["IT Act, 2000"]


def test_the_adapter_returns_a_whole_act_not_just_the_matching_sections(monkeypatch):
    """The defect in one line: a phrase search returns the handful of sections containing the
    phrase, and that was mistaken for the Act."""
    act_items = [_item("DPDP Act, 2023", str(n), f"s{n}") for n in range(1, 45)]
    hit_items = [act_items[15]]

    def fake_get(_client, _path, **params):
        q = params.get("query", "")
        return _wrap(act_items if q.startswith(A.ACT_NAME_FIELD + ":") else hit_items,
                     total=len(act_items) if q.startswith(A.ACT_NAME_FIELD) else 19)

    monkeypatch.setattr(A, "_get", fake_get)
    monkeypatch.setattr("backend.pipeline.fetch.seed_cache_many", lambda *a, **k: None)
    docs = A._search_in_dspace(None, {"name": "India Code"}, '"personal data" AND "outside India"',
                               Economy.IN, [], log=lambda _m: None)
    assert len(docs) == 44
    assert {d.law_name for d in docs} == {"DPDP Act, 2023"}


def test_every_section_of_one_act_shares_one_score(monkeypatch):
    """The score ranks LAWS. Sections of one Act competing against each other on separate
    scores is what let a run keep section 7 of an Act and drop section 16 of the same Act."""
    act_items = [_item("DPDP Act, 2023", str(n), f"s{n}") for n in range(1, 6)]
    monkeypatch.setattr(A, "_get", lambda *a, **k: _wrap(act_items, total=19))
    monkeypatch.setattr("backend.pipeline.fetch.seed_cache_many", lambda *a, **k: None)
    docs = A._search_in_dspace(None, {}, '"x"', Economy.IN, [], log=lambda _m: None)
    assert len({d.relevance_score for d in docs}) == 1


# ── the budget: what one unit of `discovery_max_docs` buys ─────────────────────────────────

def _doc(law, sec, score):
    return DiscoveredDoc(
        doc_id=f"IN:{law}:{sec}", economy=Economy.IN, title=f"{law} — Section {sec}",
        law_name=law, source_url=f"https://indiacode.gov.in/handle/{law}/{sec}",
        portal="India Code", fmt=DocFormat.HTML, relevance_score=score,
        discovery_tag=DiscoveryTag.NEW)


def test_a_section_unit_source_spends_the_budget_on_laws():
    """Three Acts of forty sections each is THREE documents' worth of budget, not 120."""
    docs = [_doc(f"Act {a}", s, 10 - a) for a in range(5) for s in range(40)]
    kept = D._cap(docs, max_docs=3, section_unit=True)
    assert len({d.law_name for d in kept}) == 3
    assert len(kept) == 120
    assert D._budget_used(kept, section_unit=True) == 3


def test_an_admitted_law_keeps_all_of_its_sections():
    """A half-harvested Act is worse than a missing one: the indicator it answers can sit in
    the half that was cut, and the run still reports evidence for that law."""
    docs = [_doc("Act A", s, 5.0) for s in range(40)] + [_doc("Act B", s, 4.0) for s in range(40)]
    kept = D._cap(docs, max_docs=1, section_unit=True)
    assert {d.law_name for d in kept} == {"Act A"}
    assert len(kept) == 40


def test_an_ordinary_source_is_capped_exactly_as_before():
    docs = [_doc(f"Act {a}", 0, 10 - a) for a in range(30)]
    assert len(D._cap(docs, max_docs=18, section_unit=False)) == 18
    assert D._budget_used(docs, section_unit=False) == 30


def test_the_india_lane_declares_its_unit_in_yaml():
    """The code reads `unit: section` rather than testing `economy == IN`, so the declaration
    has to actually be there or the cap silently reverts to counting provisions."""
    from backend.pipeline.discovery import load_sources
    india = [s for s in load_sources() if s.get("adapter") == "in_dspace"]
    assert india and india[0].get("unit") == "section"
    assert india[0].get("queries_p6") and india[0].get("queries_p7")


def test_the_india_query_pack_is_phrases_not_law_names():
    """The generated pack's name fragments (`companies act`, `labour act`) are built for a
    name-only portal. Fired at this full-text engine they returned the Indian Reserve Forces
    Act 1888 and the Bonded Labour System (Abolition) Act."""
    from backend.pipeline.discovery import load_sources
    india = [s for s in load_sources() if s.get("adapter") == "in_dspace"][0]
    for q in india["queries_p6"] + india["queries_p7"]:
        assert '"' in q, f"{q!r} is not a phrase query"


# ── the section marker: 53 of 125 sections were cited as "(document)" ──────────────────────

def _sec(number, text):
    return {"handle": "1/1", "name": "H", "metadata": {
        "dc.identifier.collection": [{"value": "SECTION"}],
        "dc.identifier.section_number": [{"value": number}],
        "dc.identifier.section_page_note": [{"value": text}],
        "dc.identifier.act_name": [{"value": "The Information Technology Act, 2000"}],
        "dc.identifier.state_name": [{"value": "CENTRAL"}]}}


@pytest.mark.parametrize("number, raw, expect", [
    # The four shapes India Code actually publishes, measured across the IT Act 2000 and the
    # DPDP Act 2023: 64 sections open on "(1)", 53 on prose, 33 on a footnote marker, 16 on
    # their own number, 3 on a number with a space before the stop.
    ("86", "(1) If any difficulty arises in giving effect to the provisions",
     "86. (1) If any difficulty arises in giving effect to the provisions"),
    ("66E", "Whoever, intentionally or knowingly captures the image",
     "66E. Whoever, intentionally or knowingly captures the image"),
    ("40A", "1 [40A. Duties of subscriber of Electronic Signature Certificate. --In respect]",
     "40A. Duties of subscriber of Electronic Signature Certificate. --In respect"),
    ("21", "21. Licence to issue Certificates. --(1) Subject to the provisions",
     "21. Licence to issue Certificates. --(1) Subject to the provisions"),
    # A space before the stop, and the bracket the marker opened is closed mid-line — so the
    # orphaned closer goes too, rather than being left in the snippet as punctuation the
    # statute never wrote.
    ("91", "91 . [ Amendment of Act 45 of 1860 .] Omitted",
     "91. Amendment of Act 45 of 1860 . Omitted"),
    # A closing bracket where the marker opens — the portal's own rendering, not a typo of ours.
    ("70B", "1 ]70B. Indian Computer Emergency Response Team to serve as national agency",
     "70B. Indian Computer Emergency Response Team to serve as national agency"),
    # The footnote number absent, bracket alone.
    ("79A", "[79A. Central Government to notify Examiner of Electronic Evidence. --The]",
     "79A. Central Government to notify Examiner of Electronic Evidence. --The"),
])
def test_the_section_marker_appears_exactly_once_at_the_front(number, raw, expect):
    """`_NUMBERED_RE` needs a CAPITAL after the stop — the guard that stops every "26. 3"
    cross-reference in a statute from opening a new provision. The old seed prepended the
    number unconditionally, producing "69B. 1 [69B. Power …" and "21. 21. Licence …", and a
    doubled marker is not a marker: the section fell to the whole-document fallback and was
    cited with no article number at all."""
    assert A.body_text(_sec(number, raw)) == expect


def test_a_section_repealed_in_its_text_is_dropped(monkeypatch):
    """India Code keeps omitted sections in place and records the repeal in the TEXT, not in
    `dc.identifier.repealed`, so the in-force flag says nothing. The IT Act carries 15 of them
    and a repealed provision scores zero."""
    live = _sec("43A", "Compensation for failure to protect data. --Where a body corporate")
    dead = _sec("49", "[Composition of Cyber Appellate Tribunal.] Omitted by the Finance Act, 2017")
    assert not A.is_omitted(live)
    assert A.is_omitted(dead)
    monkeypatch.setattr(A, "_get", lambda *a, **k: _wrap([live, dead]))
    assert [A._md(i, "dc.identifier.section_number")
            for i in A.act_sections(None, "The Information Technology Act, 2000")] == ["43A"]


# ── the portal's own query syntax (2026-12-22) ─────────────────────────────────────────────

@pytest.mark.parametrize("phrase, inner", [
    # a conjunction: one sentence first, then anywhere in the section
    ('"stored" AND "in India"', ['"stored" AND "in India" AND "stored in India"~30', '"stored" AND "in India"']),
    # an exact phrase, or syntax a person wrote: sent as it is
    ('"held in Exampleland"', ['"held in Exampleland"']),
    ('"server"', ['"server"']),
    ('"a" OR "b" AND "c"', ['"a" OR "b" AND "c"']),
    ('"a b"~5', ['"a b"~5']),
])
def test_query_forms_are_scoped_and_ordered_tightest_first(phrase, inner):
    assert A.query_forms(phrase) == [f"{A.SECTION_SCOPE} AND ({q})" for q in inner]
    assert A.query_forms("") == []


def test_the_loose_form_is_asked_only_when_the_tight_one_names_no_act(monkeypatch):
    asked = []

    def fake_get(_client, _path, **params):
        asked.append(params["query"])
        return _wrap([] if "~" in params["query"] else [_item("Example Act", "1", "h")])

    monkeypatch.setattr(A, "_get", fake_get)
    total, acts = A.scoped_phrase_acts(None, '"x" AND "y"')
    assert total == 1 and list(acts) == ["Example Act"] and len(asked) == 2
    asked.clear()
    A.scoped_phrase_acts(None, '"only one"')
    assert len(asked) == 1


@pytest.mark.parametrize("per_indicator, forms, scoped", [
    (True, True, True), (True, False, False), (False, True, False)])
def test_query_forms_are_off_with_either_switch(monkeypatch, per_indicator, forms, scoped):
    asked = []
    monkeypatch.setattr(D.settings, "discovery_per_indicator", per_indicator)
    monkeypatch.setattr(D.settings, "discovery_in_query_forms", forms)
    monkeypatch.setattr(A, "_get", lambda _c, _p, **k: asked.append(k["query"]) or _wrap([]))
    A._search_in_dspace(None, {"queries_by_indicator": {"P6-I1": ["x"]}}, '"x y"', Economy.IN, [],
                        log=lambda _m: None)
    assert asked[0].startswith(A.SECTION_SCOPE) is scoped
    if not scoped:
        assert asked == ['"x y"']


def test_an_act_is_seeded_in_one_index_write(monkeypatch, tmp_path):
    from backend.pipeline import fetch
    monkeypatch.setattr(type(D.settings), "cache_path", property(lambda self: tmp_path))
    writes = []
    real = fetch._save_index
    monkeypatch.setattr(fetch, "_save_index", lambda idx: writes.append(len(idx)) or real(idx))
    act = [_item("Example Act", str(n), f"s{n}", body=f"Text {n}.") for n in range(1, 21)]
    monkeypatch.setattr(A, "_get", lambda *a, **k: _wrap(act))
    docs = A._search_in_dspace(None, {}, '"x"', Economy.IN, [], log=lambda _m: None)
    assert len(docs) == 20 and writes == [20]
    idx = fetch._load_index()
    assert {d.source_url for d in docs} == set(idx)
    e = idx[docs[4].source_url]
    assert b"5. Text 5." in (tmp_path / e["file"]).read_bytes() and e["engine"] == "api"
