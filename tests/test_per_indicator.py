"""Per-indicator discovery (`backend/pipeline/per_indicator.py`): the term picker, document
attribution, the budget floor, and the off switch that restores the pillar-keyed behaviour.

The three FROZEN_* functions below are verbatim copies of the term pickers this feature
deleted (`adapter_china._search_terms`, `adapter_indonesia._search_terms`,
`adapter_russia._queries`, as of commit 5c181c7). They are the definition of "today's
behaviour" for the ablation: with the switch off, the shared picker must return exactly what
they returned, on the shipped `data/sources.yaml` entries and on synthetic ones.
"""
from __future__ import annotations

from itertools import zip_longest

import pytest

from backend.config import settings
from backend.pipeline import discovery, per_indicator
from backend.pipeline.per_indicator import Term, cap_with_floor, legacy_terms, pick_terms
from backend.rdtii import get_indicators
from backend.rdtii.query_terms_i18n import NATIVE_QUERY_TERMS
from backend.schemas import DiscoveredDoc, DocFormat, Economy


# ───────────── frozen legacy copies (do not edit: they ARE the reference) ─────────────
def FROZEN_cn(query, src, indicators):
    terms = []
    pillars = {getattr(ind, "pillar", None) for ind in indicators}
    for p in (6, 7):
        if p in pillars:
            terms.extend(src.get(f"queries_p{p}") or [])
    if query:
        terms.append(query)
    if not terms and indicators:
        zh = NATIVE_QUERY_TERMS.get("zh", {})
        for ind in indicators:
            ind_terms = zh.get(getattr(ind, "indicator_id", ""), [])
            if ind_terms:
                terms.append(ind_terms[0])
    seen, out = set(), []
    for t in terms:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) >= 6:
            break
    return out


def FROZEN_id(query, src, indicators):
    pillars = {getattr(ind, "pillar", None) for ind in indicators}
    lists = [(src.get(f"queries_p{p}") or [])[:6] for p in (6, 7) if p in pillars]
    terms = [t for group in zip_longest(*lists) for t in group if t]
    if query:
        terms.append(query)
    cap = 6 * max(1, len(lists))
    seen, out = set(), []
    for t in terms:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) >= cap:
            break
    return out


def FROZEN_ru(src, indicators, query):
    terms = []
    pillars = {getattr(ind, "pillar", None) for ind in indicators}
    for p in (6, 7):
        if p in pillars:
            terms.extend(src.get(f"queries_p{p}") or [])
    if query:
        terms.append(query)
    seen, out = set(), []
    for t in terms:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _shipped(adapter):
    return [s for s in discovery.load_sources() if s.get("adapter") == adapter]


def _without_new_key(src):
    return {k: v for k, v in src.items() if k != "queries_by_indicator"}


SYNTH = [
    {},
    {"queries_p6": [f"a{i}" for i in range(9)]},
    {"queries_p7": ["x", "y", "x", ""]},
    {"queries_p6": ["a", "b"], "queries_p7": ["b", "c", "d", "e", "f", "g", "h"]},
    {"queries_p6": [f"p6-{i}" for i in range(8)], "queries_p7": [f"p7-{i}" for i in range(8)],
     "queries": ["blind"]},
]
PILLARS = [6, 7, None, 8]
QUERIES = ["", "fallback", "a"]


@pytest.fixture
def switch(monkeypatch):
    def _set(on: bool):
        monkeypatch.setattr(settings, "discovery_per_indicator", on)
    return _set


def _cases():
    for adapter in ("cn_portal", "id_bpk", "ru_ips"):
        for s in _shipped(adapter):
            yield adapter, s
    for s in SYNTH:
        for adapter in ("cn_portal", "id_bpk", "ru_ips"):
            yield adapter, s


PROFILE = {
    "cn_portal": (FROZEN_cn, dict(legacy_total_cap=6, native_lang="zh")),
    "id_bpk": (FROZEN_id, dict(legacy_pillar_cap=6)),
    "ru_ips": (lambda q, s, i: FROZEN_ru(s, i, q), {}),
}


# ───────────── off switch ─────────────
@pytest.mark.parametrize("on", [False, True])
def test_legacy_identity_with_unchanged_sources_entries(switch, on):
    """Switch OFF: the shared picker returns exactly the frozen legacy list for every shipped
    CN/ID/RU entry and synthetic configs. Switch ON with the new key REMOVED (a source that
    has not adopted `queries_by_indicator:`): also identical — such a source behaves as today."""
    switch(on)
    n = 0
    for adapter, src in _cases():
        frozen, prof = PROFILE[adapter]
        src = src if not on else _without_new_key(src)
        for pillar in PILLARS:
            inds = get_indicators(pillar)
            for q in QUERIES:
                want = frozen(q, src, inds)
                got = [t.text for t in pick_terms(src, inds, q, **prof)]
                assert got == want, (adapter, pillar, q, src.get("name"))
                assert all(t.indicators == () for t in pick_terms(src, inds, q, **prof))
                n += 1
    assert n > 100


def test_shipped_sources_keep_their_legacy_lists_for_the_switch():
    """The ablation needs the pillar-keyed lists to stay in sources.yaml beside the new key."""
    for adapter in ("cn_portal", "id_bpk", "ru_ips"):
        for s in _shipped(adapter):
            assert s.get("queries_by_indicator"), adapter
            assert s.get("queries_p6") and s.get("queries_p7"), adapter


def test_discover_live_generic_lane_off_is_legacy(switch, monkeypatch):
    """A per-term adapter (in_dspace shape) with the switch off is called with exactly
    `_source_queries(src, pillar)` — today's list — in today's order."""
    switch(False)
    from backend.pipeline import portal
    calls = []

    def _stub(client, src, query, economy, indicators, log):
        calls.append(query)
        return []

    src = {"economy": "IN", "name": "stub", "adapter": "stub_terms",
           "queries_p6": ["one", "two"], "queries_by_indicator": {"P6-I1": ["new"]}}
    portal.register("stub_terms", _stub)
    monkeypatch.setattr(discovery, "load_sources", lambda: [src])
    discovery.discover_live(Economy.IN, pillar=6, max_docs=5, log=lambda *_: None)
    assert calls == discovery._source_queries(src, 6) == ["one", "two"]
    calls.clear()
    switch(True)
    discovery.discover_live(Economy.IN, pillar=6, max_docs=5, log=lambda *_: None)
    assert calls[0] == "new" and "one" in calls   # P6-I2..I4 fall back to the pillar list


# ───────────── the picker ─────────────
def test_round_robin_dedupe_and_merge(switch):
    switch(True)
    src = {"queries_by_indicator": {
        "P6-I1": ["a1", "a2", "shared"],
        "P6-I2": ["b1", "Shared ", "b3"],
        "P6-I3": ["c1"],
        "P6-I4": ["d1", "d2"]}}
    got = pick_terms(src, get_indicators(6))
    assert [t.text for t in got] == ["a1", "b1", "c1", "d1", "a2", "Shared ", "d2", "b3"]
    shared = got[5]
    assert shared.indicators == ("P6-I2", "P6-I1")
    assert got[0].indicators == ("P6-I1",)


def test_no_cap_by_default_and_optional_cap(switch, monkeypatch):
    switch(True)
    src = {"queries_by_indicator": {"P7-I3": [f"t{i}" for i in range(20)]}}
    inds = [i for i in get_indicators(7) if i.indicator_id == "P7-I3"]
    assert len(pick_terms(src, inds)) == 20
    monkeypatch.setattr(settings, "discovery_terms_per_indicator_cap", 3)
    assert len(pick_terms(src, inds)) == 3
    monkeypatch.setattr(settings, "discovery_terms_per_indicator_cap", 0)
    assert len(pick_terms(dict(src, max_terms_per_indicator=2), inds)) == 2


def test_any_indicator_id_and_fallbacks_are_attributed(switch):
    """The mechanism is pillar-agnostic: a P12 id works; an uncovered indicator falls back to
    its pillar list, then native terms, then the caller's fallback — attributed, not silent."""
    switch(True)

    class Ind:
        def __init__(self, i):
            self.indicator_id, self.pillar = i, int(i[1:].split("-")[0])

    inds = [Ind("P12-I1"), Ind("P12-I2"), Ind("P9-I1")]
    src = {"queries_by_indicator": {"P12-I1": ["tariff"]}, "queries_p12": ["pillar twelve"]}
    got = pick_terms(src, inds, ["generic"])
    assert got[0] == Term("tariff", ("P12-I1",))
    assert Term("pillar twelve", ("P12-I2",)) in got
    assert Term("generic", ("P9-I1",)) in got
    assert per_indicator.describe(got, inds) == {"P12-I1": 1, "P12-I2": 1, "P9-I1": 1}


def test_shipped_vocabulary_covers_all_nine_indicators():
    for adapter in ("cn_portal", "id_bpk", "ru_ips", "in_dspace"):
        for s in _shipped(adapter):
            qbi = s.get("queries_by_indicator") or {}
            for ind in get_indicators(None):
                assert len(qbi.get(ind.indicator_id) or []) >= 2, (adapter, ind.indicator_id)


# ───────────── attribution ─────────────
def _doc(n, score=0.5, inds=(), title=None):
    d = DiscoveredDoc(doc_id=f"d{n}", economy=Economy.CN, title=title or f"law {n}",
                      source_url=f"https://x/{n}", portal="p", fmt=DocFormat.HTML,
                      relevance_score=score)
    for i in inds:
        per_indicator.attribute(d, Term(f"term-{i}", (i,)))
    return d


def test_attribution_is_recorded_and_merged():
    a = _doc(1, inds=["P6-I1"])
    b = _doc(1, inds=["P6-I4"])
    per_indicator.attribute(a, Term("term-P6-I1", ("P6-I1",)))     # idempotent
    per_indicator.merge_attribution(a, b)
    assert a.found_by_terms == ["term-P6-I1", "term-P6-I4"]
    assert a.found_by_indicators == ["P6-I1", "P6-I4"]


def test_dedup_by_law_title_keeps_attribution_of_the_dropped_copies():
    a = _doc(1, score=0.9, inds=["P6-I1"], title="Same Law 2020")
    b = _doc(2, score=0.1, inds=["P7-I3"], title="Same Law 2020")
    kept = discovery._dedup_by_law_title([a, b])
    assert len(kept) == 1
    assert set(kept[0].found_by_indicators) == {"P6-I1", "P7-I3"}


def test_summary_logs_a_loud_line_for_a_zero_indicator():
    lines = []
    per_indicator.summarize([_doc(1, inds=["P6-I1"])], {"P6-I1": 2, "P6-I2": 1},
                            ["P6-I1", "P6-I2", "P6-I3"], lines.append)
    assert any("P6-I1: 2 term(s) fired, 1 document(s)" in l for l in lines)
    zero = [l for l in lines if "ZERO DOCUMENTS" in l]
    assert len(zero) == 2 and any("P6-I3" in l and "no term" in l for l in zero)
    assert all(l.startswith(per_indicator.PREFIX) for l in lines)


def test_runview_recognises_the_new_prefix():
    from frontend import runview
    assert runview._STAGE_OF["discovery_terms"] == 0


# ───────────── the budget floor ─────────────
def test_floor_keeps_each_indicator_and_total_equals_budget():
    docs = [_doc(i, score=1 - i / 100, inds=["P6-I1"]) for i in range(10)]
    docs += [_doc(50, score=0.2, inds=["P6-I3"]), _doc(51, score=0.1, inds=["P6-I3"]),
             _doc(52, score=0.05, inds=["P6-I3"])]
    kept = cap_with_floor(docs, 5, ["P6-I1", "P6-I2", "P6-I3"], floor=2)
    assert len(kept) == 5
    assert [d.doc_id for d in kept] == ["d0", "d1", "d2", "d50", "d51"]   # score order kept
    plain = cap_with_floor(docs, 5, ["P6-I1", "P6-I3"], floor=0)
    assert plain == docs[:5]


def test_floor_counts_a_shared_document_once_for_every_indicator_it_serves():
    shared = _doc(0, score=0.9, inds=["P6-I1", "P6-I2"])
    rest = [_doc(i, score=0.8 - i / 100, inds=["P6-I1"]) for i in range(1, 6)]
    low = [_doc(9, score=0.01, inds=["P6-I2"])]
    kept = cap_with_floor([shared] + rest + low, 3, ["P6-I1", "P6-I2"], floor=1)
    # P6-I1 and P6-I2 are both satisfied by the shared doc: no slot is spent on d9
    assert [d.doc_id for d in kept] == ["d0", "d1", "d2"]
    kept2 = cap_with_floor([shared] + rest + low, 3, ["P6-I1", "P6-I2"], floor=2)
    assert "d9" in [d.doc_id for d in kept2] and len(kept2) == 3


def test_floor_round_robin_when_floors_exceed_budget():
    docs = []
    for k, ind in enumerate(["A", "B", "C"]):
        docs += [_doc(10 * k + j, score=1 - (10 * k + j) / 100, inds=[ind]) for j in range(3)]
    kept = cap_with_floor(docs, 3, ["A", "B", "C"], floor=2)
    assert sorted(d.found_by_indicators[0] for d in kept) == ["A", "B", "C"]


def test_floor_section_unit_admits_whole_laws():
    a = [_doc(i, score=0.9, inds=["P7-I1"], title="Act A") for i in range(3)]
    b = [_doc(10 + i, score=0.5, inds=["P7-I1"], title="Act B") for i in range(2)]
    c = [_doc(20, score=0.1, inds=["P7-I5"], title="Act C")]
    for d in a + b + c:
        d.law_name = d.title
    kept = cap_with_floor(a + b + c, 2, ["P7-I1", "P7-I5"], floor=1,
                          unit_of=discovery._budget_key)
    assert {d.title for d in kept} == {"Act A", "Act C"} and len(kept) == 4


def test_discover_live_applies_the_floor_only_when_switched_on(switch, monkeypatch):
    from backend.pipeline import portal
    hi = [_doc(i, score=0.9 - i / 1000, inds=["P6-I1"]) for i in range(6)]
    lo = [_doc(99, score=0.05, inds=["P6-I4"])]

    def _stub(client, src, query, economy, indicators, log):
        return [d.model_copy(deep=True) for d in hi + lo]

    src = {"economy": "CN", "name": "stub", "adapter": "stub_floor",
           "queries_by_indicator": {"P6-I1": ["x"]}}
    portal.register("stub_floor", _stub, enumerates_portal=True)
    monkeypatch.setattr(discovery, "load_sources", lambda: [src])
    monkeypatch.setattr(settings, "discovery_indicator_floor", 1)
    switch(True)
    on = discovery.discover_live(Economy.CN, pillar=6, max_docs=3, log=lambda *_: None)
    assert "d99" in [d.doc_id for d in on] and len(on) == 3
    switch(False)
    off = discovery.discover_live(Economy.CN, pillar=6, max_docs=3, log=lambda *_: None)
    assert "d99" not in [d.doc_id for d in off] and len(off) == 3


# ───────────── adapters: attribution and the in-lane floor (Russia) ─────────────
def test_russia_attributes_rows_and_keeps_each_indicator_in_its_own_budget(monkeypatch, switch):
    """ru_ips cuts INSIDE the lane (it fetches bodies only for its budget), so the floor must
    act there too: a low-scoring row found only by P6-I3's term is fetched although the
    P6-I1 term's rows outrank it, and every document carries its term(s) and indicator(s)."""
    import test_ru_principal_laws as T
    from backend.pipeline import adapter_russia as RU
    from backend.pipeline import portal as P

    big = T.FZ_LIST.read_text(encoding="utf-8")
    lone = ('<table class="list_elem"><span class="tiny_italic_bold">Действует</span>'
            '<a href="?nd=900000001">x</a><a class="bold" href="#">Приказ от 01.01.2020 № 1'
            '</a><span class="bold">Об утверждении порядка</span></table>')

    def fake_get(_client, url, _log, tries=4, **_kw):
        if "autocomplete" in url:
            return T._Resp(T.AUTOCOMPLETE)
        if "list_itself" in url and "a3=" in url:
            return T._Resp(big if RU._cp1251("персональных данных") in url else lone)
        return None

    monkeypatch.setattr(P, "portal_get", fake_get)
    monkeypatch.setattr(RU, "_seed_body", lambda *_a: True)
    monkeypatch.setattr(RU, "_current_body_url", lambda c, row, log: RU.body_url(row["nd"]))
    monkeypatch.setattr(settings, "discovery_max_docs", 3)
    monkeypatch.setattr(settings, "discovery_indicator_floor", 1)
    src = {"name": "IPS", "queries_p6": ["персональных данных"],
           "queries_by_indicator": {"P6-I1": ["персональных данных"], "P6-I3": ["порядка"]}}
    switch(True)
    docs = RU.search_ru_ips(None, src, "", Economy.RU, get_indicators(6), log=lambda *_: None)
    assert len(docs) == 3
    lone_doc = [d for d in docs if "900000001" in d.source_url]
    assert lone_doc and lone_doc[0].found_by_indicators == ["P6-I3"]
    assert lone_doc[0].found_by_terms == ["порядка"]
    assert all(d.found_by_indicators for d in docs)
    switch(False)
    docs = RU.search_ru_ips(None, src, "", Economy.RU, get_indicators(6), log=lambda *_: None)
    assert not any("900000001" in d.source_url for d in docs)   # legacy: one term, no floor


def test_indonesia_merges_attribution_when_two_terms_find_one_document(monkeypatch, switch):
    import test_adapter_indonesia as T
    from backend.pipeline import adapter_indonesia as ID
    html = T.FIXTURE.read_text(encoding="utf-8", errors="replace")

    class _Res:
        body = html.encode()

    monkeypatch.setattr(ID.scrapling_fetch, "available", lambda: True)
    monkeypatch.setattr(ID.scrapling_fetch, "fetch", lambda url, **kw: _Res())
    monkeypatch.setattr(ID.robots, "allowed", lambda *a, **k: (True, ""))
    switch(True)
    lines = []
    src = {"queries_by_indicator": {"P7-I1": ["subjek data pribadi"], "P7-I4": ["pejabat"]}}
    docs = ID.search_id_bpk(None, src, "", Economy.ID, get_indicators(7), log=lines.append)
    assert docs and all(set(d.found_by_indicators) == {"P7-I1", "P7-I4"} for d in docs)
    yields = [l for l in lines if l.startswith(per_indicator.PREFIX)]
    assert len(yields) == 2 and "0 new" in yields[1]


def test_term_yield_lines_are_silent_with_the_switch_off(switch):
    lines = []
    switch(False)
    per_indicator.log_term_yield(lines.append, "x", 1, 1, per_indicator.Term("a"), 3, 2)
    assert lines == []
    switch(True)
    per_indicator.log_term_yield(lines.append, "x", 1, 1, per_indicator.Term("a", ("P6-I1",)), 3, 2)
    assert lines and lines[0].startswith(per_indicator.PREFIX) and "P6-I1" in lines[0]


# ───────────── merging lanes, and the early cut (2026-12-19) ─────────────
def test_dedup_per_indicator_keeps_the_best_score_and_every_lanes_attribution():
    """One law found by a search lane (highlight spaces in its title, a low title score) and by
    a full-text lane (its own name, a high score): ONE record, the higher score, both lanes'
    indicators. Legacy (switch off) is untouched: different keys, scores as they were."""
    search = _doc(1, score=0.68, inds=["P7-I1"], title="\u200b中华人民共和国 甲乙 管理办法")
    screened = _doc(2, score=0.9, inds=["P7-I3"], title="中华人民共和国甲乙管理办法")
    kept = discovery._dedup_by_law_title([search, screened], per_indicator=True)
    assert len(kept) == 1
    assert kept[0].relevance_score == 0.9
    assert set(kept[0].found_by_indicators) == {"P7-I1", "P7-I3"}

    a = _doc(1, score=0.68, inds=["P7-I1"], title="\u200b中华人民共和国 甲乙 管理办法")
    b = _doc(2, score=0.9, inds=["P7-I3"], title="中华人民共和国甲乙管理办法")
    legacy = discovery._dedup_by_law_title([a, b])
    assert sorted(d.relevance_score for d in legacy) == [0.68, 0.9]


def test_dedup_per_indicator_keys_a_resolved_issuance_notice_on_the_instruments_name():
    notice = _doc(1, score=0.75, inds=["P7-I4"], title="某部关于印发《丙丁暂行办法》的通知")
    notice.law_name = "丙丁暂行办法"
    gazette = _doc(2, score=0.9, inds=["P7-I1"], title="丙丁暂行办法")
    gazette.law_name = "丙丁暂行办法"
    kept = discovery._dedup_by_law_title([notice, gazette], per_indicator=True)
    assert len(kept) == 1 and kept[0].relevance_score == 0.9
    assert set(kept[0].found_by_indicators) == {"P7-I1", "P7-I4"}
    assert len(discovery._dedup_by_law_title([notice, gazette])) == 2      # legacy


def test_early_cut_is_per_lane_so_a_later_lane_is_not_starved(switch, monkeypatch):
    """The cause of China's budget-dependent pillar-7 result (9 -> 4 -> 12 gold at 22/40/80):
    `max_docs * 3` was counted over every lane's admitted rows, so a lane that runs first and
    returns many rows used up the headroom of the lane after it — the gazette lane was admitted
    ONE row at budget 22 and 36 at 40. Each lane now has its own cut (switch on); the switch-off
    run is the legacy shared count."""
    from backend.pipeline import portal
    first = [_doc(i, score=0.80 - i / 1000, title=f"first lane law {i}") for i in range(12)]
    later = [_doc(100 + i, score=0.95 - i / 100, title=f"later lane law {i}") for i in range(3)]

    def _lane(rows):
        def _stub(client, src, query, economy, indicators, log):
            return [d.model_copy(deep=True) for d in rows]
        return _stub

    portal.register("stub_first", _lane(first), enumerates_portal=True)
    portal.register("stub_later", _lane(later), enumerates_portal=True)
    srcs = [{"economy": "CN", "name": "first", "adapter": "stub_first",
             "queries_by_indicator": {"P6-I1": ["x"]}},
            {"economy": "CN", "name": "later", "adapter": "stub_later"}]
    monkeypatch.setattr(discovery, "load_sources", lambda: srcs)
    monkeypatch.setattr(settings, "discovery_indicator_floor", 0)
    switch(True)
    on = discovery.discover_live(Economy.CN, pillar=6, max_docs=2, log=lambda *_: None)
    assert [d.doc_id for d in on] == ["d100", "d101"]
    switch(False)
    off = discovery.discover_live(Economy.CN, pillar=6, max_docs=2, log=lambda *_: None)
    assert [d.doc_id for d in off] == ["d100", "d0"]       # legacy: later lane got ONE row in


# ───────────── per-lane quotas (2026-12-22) ─────────────
def test_split_budget_is_exact_at_the_deployed_total_and_never_takes_a_slot_back():
    split = per_indicator.split_budget
    adds = {"x": 30, "y": 8, "off": 0}
    assert split(22 + 38, 22, adds) == (22, {"x": 30, "y": 8})
    prev = (0, {"x": 0, "y": 0})
    for total in range(1, 140):
        base, held = split(total, 22, adds)
        assert base + sum(held.values()) == total
        assert base >= prev[0] and all(held[k] >= prev[1][k] for k in held)
        prev = (base, held)
    assert prev[1] == {"x": 30, "y": 8}          # a lane never gets more than its adds_docs


def _two_lanes(monkeypatch, n_base=12, n_lane=6, adds=3, shared=()):
    """A base lane scoring 0.7 downwards and a screened lane whose every row scores 0.9."""
    from backend.pipeline import portal
    base = [_doc(i, score=0.70 - i / 100, title=f"base law {i}") for i in range(n_base)]
    lane = [_doc(100 + i, score=0.90, title=f"screened rule {i}") for i in range(n_lane)]
    lane += [_doc(200 + i, score=0.90, title=f"base law {i}") for i in shared]

    def _stub(rows):
        return lambda *a, **k: [d.model_copy(deep=True) for d in rows]

    portal.register("stub_base", _stub(base), enumerates_portal=True)
    portal.register("stub_lane", _stub(lane), enumerates_portal=True)
    srcs = [{"economy": "CN", "name": "base", "adapter": "stub_base",
             "queries_by_indicator": {"P6-I1": ["x"]}},
            {"economy": "CN", "name": "lane", "adapter": "stub_lane", "adds_docs": adds}]
    monkeypatch.setattr(discovery, "load_sources", lambda: srcs)
    monkeypatch.setattr(settings, "discovery_max_docs", 5)
    monkeypatch.setattr(settings, "discovery_indicator_floor", 0)


def _run(max_docs=None):
    docs = discovery.discover_live(Economy.CN, pillar=6, max_docs=max_docs, log=lambda *_: None)
    names = {d.title for d in docs}
    return names, sum(n.startswith("base") for n in names), len(names)


def test_a_supplementary_lane_fills_only_its_own_slots(switch, monkeypatch):
    _two_lanes(monkeypatch)
    switch(True)
    assert _run()[1:] == (5, 8)                  # 5 base + 3 lane, although all 6 lane rows win
    monkeypatch.setattr(settings, "discovery_lane_quotas", False)
    assert _run()[1:] == (2, 8)                  # the shared cut: the lane took base slots
    monkeypatch.setattr(settings, "discovery_lane_quotas", True)
    switch(False)
    assert _run()[1:] == (2, 8)                  # per-indicator off = legacy, whatever the switch


def test_kept_sets_are_nested_as_the_budget_grows(switch, monkeypatch):
    _two_lanes(monkeypatch)
    switch(True)
    prev: set = set()
    for budget in range(1, 16):
        names, _, n = _run(budget)
        assert n == min(budget, 15) and prev <= names
        prev = names


def test_unused_lane_slots_stay_empty_unless_spill_is_on(switch, monkeypatch):
    _two_lanes(monkeypatch, n_lane=1)
    switch(True)
    assert _run()[1:] == (5, 6)
    monkeypatch.setattr(settings, "discovery_lane_quota_spill", True)
    assert _run()[1:] == (7, 8)


def test_a_law_both_lanes_find_costs_one_slot_and_can_enter_by_either(switch, monkeypatch):
    """Law 0 leads the base cut, so the lane's slots go to other rows; law 9 is below the base
    cut and enters on a lane slot."""
    _two_lanes(monkeypatch, n_lane=0, shared=(0, 9))
    switch(True)
    names, base, n = _run()
    assert {"base law 0", "base law 9"} <= names and n == 6


def test_the_floor_applies_inside_the_base_budget(switch, monkeypatch):
    from backend.pipeline import portal
    hi = [_doc(i, score=0.9 - i / 1000, inds=["P6-I1"], title=f"hi {i}") for i in range(6)]
    lo = [_doc(50, score=0.05, inds=["P6-I4"], title="lo")]
    lane = [_doc(100 + i, score=0.95, inds=["P6-I4"], title=f"lane {i}") for i in range(4)]
    portal.register("stub_base", lambda *a, **k: [d.model_copy(deep=True) for d in hi + lo],
                    enumerates_portal=True)
    portal.register("stub_lane", lambda *a, **k: [d.model_copy(deep=True) for d in lane],
                    enumerates_portal=True)
    monkeypatch.setattr(discovery, "load_sources", lambda: [
        {"economy": "CN", "name": "b", "adapter": "stub_base", "queries_by_indicator": {"P6-I1": ["x"]}},
        {"economy": "CN", "name": "l", "adapter": "stub_lane", "adds_docs": 2}])
    monkeypatch.setattr(settings, "discovery_max_docs", 3)
    monkeypatch.setattr(settings, "discovery_indicator_floor", 1)
    switch(True)
    assert _run()[0] == {"hi 0", "hi 1", "lo", "lane 0", "lane 1"}


def test_a_source_can_set_the_base_budget_of_its_economy(switch, monkeypatch):
    _two_lanes(monkeypatch)
    srcs = discovery.load_sources()
    srcs[0]["base_docs"] = 8
    switch(True)
    assert _run()[1:] == (8, 11)                 # 8 base places + the lane's own 3
    assert _run(4)[2] == 4                       # an explicit budget is still exact
    monkeypatch.setattr(settings, "discovery_source_base_docs", False)
    assert _run()[1:] == (5, 8)
    monkeypatch.setattr(settings, "discovery_source_base_docs", True)
    switch(False)
    assert _run()[2] == 8                        # legacy runs keep discovery_max_docs
