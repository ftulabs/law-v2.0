"""The principal law of each kind an indicator needs is looked up by name and added."""
from __future__ import annotations

import sys
from types import SimpleNamespace as NS

import pytest

from backend.config import settings
from backend.pipeline import adapter_cn_regulations, law_kinds as P, portal
from backend.rdtii import law_kinds as K
from backend.rdtii.selection import indicators_of
from backend.schemas import Economy

ALL = [i for p in range(1, 13) for i in indicators_of([p])]


# ── the declaration ─────────────────────────────────────────────────────────────────────────

def test_every_indicator_of_every_pillar_names_its_kinds():
    assert {i.indicator_id for i in ALL} == set(K.INDICATOR_KINDS)
    assert {k for ks in K.INDICATOR_KINDS.values() for k in ks} <= set(K.KINDS)


@pytest.mark.parametrize("ec", [e.value for e in Economy])
def test_every_indicator_has_a_law_to_look_for_in_every_economy(ec):
    langs = K.TITLE_LANGS[ec]
    for i, kinds in K.INDICATOR_KINDS.items():
        assert any(K.groups(k, lang) for k in kinds for lang in langs), (ec, i)


def test_no_declaration_carries_an_address_a_number_or_a_year():
    for kind, names in K.KINDS.items():
        for text in names.values():
            assert "http" not in text and not any(c.isdigit() for c in text), kind


def test_the_first_kind_of_every_indicator_comes_before_any_second():
    order = list(K.kinds_of(["3.3", "4.2"]))
    assert order[:2] == ["companies", "patents"]
    assert K.kinds_of(["4.2", "4.3"])["patents"] == ["4.2", "4.3"]


# ── whose name is it ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lang,name,title", [
    ("en", "companies", "The Companies Act, 2013"),
    ("en", "corporations", "Corporations Act 2001"),
    ("en", "customs", "CUSTOMS ACT 1967"),
    ("en", "civil law", "Civil Law Act 1909"),
    ("en", "customs prohibited imports", "Customs (Prohibited Imports) Regulations 1956"),
    ("zh", "专利法", "中华人民共和国专利法"),
    ("zh", "标准化法", "中华人民共和国标准化法（2017年11月4日修订）"),
    ("mn", "гаалийн", "ГААЛИЙН ТУХАЙ /Шинэчилсэн найруулга/"),
    ("mn", "харилцаа холбооны", "XAPИЛЦAA XOЛБOOHЫ TУXAЙ"),          # Latin look-alikes
    ("th", "ศุลกากร", "พระราชบัญญัติศุลกากร พ.ศ. 2560"),
    ("ru", "О связи", "О связи"),
    ("ru", "Гражданский кодекс часть четвертая",
     "Гражданский кодекс Российской Федерации. Часть четвёртая"),
    ("id", "kepabeanan", "Kepabeanan"),
    ("lo", "ພາສີ", "ກົດໝາຍວ່າດ້ວຍ ພາສີ"),
    ("lo", "ການຊໍາລະ", "ກົດໝາຍວ່າດ້ວຍ ການຊຳລະ (ສະບັບປັບປຸງ)"),
    ("pt", "código penal", "Código Penal"),
])
def test_a_law_is_recognised_by_its_own_name(lang, name, title):
    assert P.fit(name, title, lang) >= 0.6


@pytest.mark.parametrize("lang,name,title", [
    ("en", "companies", "National Broadband Network Companies Act 2011"),
    ("en", "copyright", "Copyright (Amendment) Act 2022"),
    ("en", "child", "Child Care Act 1972"),
    ("en", "contract", "Insurance Contracts Act 1984"),
    ("zh", "专利法", "全国人民代表大会常务委员会关于修改《中华人民共和国专利法》的决定"),
    ("zh", "刑法", "中华人民共和国刑法修正案（十二）"),
    ("mn", "гаалийн", "ГААЛИЙН ТУХАЙ /Энэ хуулийг 2008 оны хуулиар хүчингүй болсонд тооцсон/"),
    ("mn", "гаалийн", "ГААЛИЙН ТУХАЙ ХУУЛЬД НЭМЭЛТ ОРУУЛАХ ТУХАЙ"),
    ("th", "ลิขสิทธิ์", "พระราชบัญญัติลิขสิทธิ์ (ฉบับที่ 5) พ.ศ. 2565"),
    ("ru", "О связи", "О внесении изменений в Федеральный закон «О связи»"),
    ("ru", "О безопасности", "О безопасности дорожного движения"),
    ("id", "kepabeanan", "Perubahan atas Undang-Undang Nomor 10 Tahun 1995 tentang Kepabeanan"),
])
def test_an_amendment_a_repealed_law_and_a_longer_name_are_not_it(lang, name, title):
    assert P.fit(name, title, lang) == 0.0


def test_among_equal_names_the_newest_text_wins():
    rows = [P.Row("COPYRIGHT ACT 1969", rank=(1969,)), P.Row("COPYRIGHT ACT 1987", rank=(1987,)),
            P.Row("Copyright Tribunal Act 1999", rank=(1999,))]
    got = P.ranked(["copyright"], lambda name, under: rows, False, "en")
    assert [r.title for r in got] == ["COPYRIGHT ACT 1987", "COPYRIGHT ACT 1969"]


# ── adding them ─────────────────────────────────────────────────────────────────────────────

def _doc(ec, url, title, score=0.5):
    return portal.make_doc(ec, url, title, "x", score=score)


def _run(monkeypatch, titles, kept, ids=("3.3",), ec=Economy.SG, silent=()):
    def rows_of(ctx):
        rows = [P.Row(t, rank=(n,), make=lambda t=t: [] if t in silent else ctx.doc(
            "https://x/" + t, t, {"name": "x"})) for n, t in enumerate(titles)]
        return lambda name, under: [] if under else rows
    monkeypatch.setitem(P._PORTALS, ec.value, rows_of)
    lines = []
    out = P.add(ec, [], [NS(indicator_id=i) for i in ids], kept, None, lines.append)
    return out, lines


def test_the_general_law_is_added_and_nothing_loses_its_place(monkeypatch):
    kept = [_doc(Economy.SG, f"https://x/{n}", f"Law {n}") for n in range(22)]
    before = list(kept)
    out, lines = _run(monkeypatch, ["Companies Act 1967", "Banking Act 1970", "Zoo Act 1980"], kept)
    assert out[:22] == before
    assert [d.title for d in out[22:]] == ["Companies Act 1967", "Banking Act 1970"]
    assert out[22].found_by_indicators == ["3.3"]
    assert "2 law(s) added" in lines[-1] and "mass_media" in lines[-1]      # says what is not there


def test_a_law_already_found_is_not_added_twice(monkeypatch):
    kept = [_doc(Economy.SG, "https://x/Companies Act 1967", "Companies Act 1967")]
    out, _ = _run(monkeypatch, ["Companies Act 1967"], kept)
    assert len(out) == 1 and out[0].found_by_terms == ["kind of law: companies"]


def test_a_law_whose_text_the_portal_does_not_give_yields_to_the_next(monkeypatch):
    out, _ = _run(monkeypatch, ["Companies Act 1967", "Companies Act 2006"], [],
                  silent=("Companies Act 2006",))
    assert [d.title for d in out] == ["Companies Act 1967"]


def test_the_switch(monkeypatch):
    six, ten = indicators_of([6]), indicators_of([10])
    assert type(settings).model_fields["discovery_law_kinds"].default == "other"
    monkeypatch.setattr(settings, "discovery_law_kinds", "other")
    assert P.on(ten) and not P.on(six) and not P.on(six + ten)
    monkeypatch.setattr(settings, "discovery_law_kinds", "all")
    assert P.on(six)
    monkeypatch.setattr(settings, "discovery_law_kinds", "off")
    assert not P.on(ten)
    monkeypatch.setattr(settings, "discovery_law_kinds", "yes")
    with pytest.raises(ValueError):
        P.on(ten)


# ── China: the present wording ──────────────────────────────────────────────────────────────

def test_an_old_print_is_read_in_its_present_wording():
    cn = Economy.CN
    old = _doc(cn, "https://www.gov.cn/gongbao/content/2001/content_1.htm", "中华人民共和国著作权法")
    twin = _doc(cn, "https://www.gov.cn/gongbao/content/2010/content_2.htm", "中华人民共和国著作权法")
    rule = _doc(cn, "https://www.gov.cn/gongbao/content/2000/content_3.htm", "中华人民共和国电信条例")
    other = _doc(cn, "https://www.gov.cn/gongbao/content/2009/content_4.htm", "电信业务经营许可管理办法")
    old.found_by_indicators, twin.found_by_indicators = ["4.5"], ["4.6"]
    laws = [["http://www.npc.gov.cn/a.html", "中华人民共和国著作权法", "2010-02-26"],
            ["http://www.npc.gov.cn/b.html", "中华人民共和国著作权法", "2020-11-19"]]
    rules = [["https://xzfg.moj.gov.cn/front/law/detail?LawID=1", "中华人民共和国电信条例", "2016-02-06"]]
    out = P.current_texts([old, twin, rule, other], (laws, rules), lambda m: None)
    assert [d.source_url for d in out] == [laws[1][0], rules[0][0], other.source_url]
    assert out[0].amendment_date == "2020-11-19"
    assert out[0].found_by_indicators == ["4.5", "4.6"]
    assert out[0].doc_id == portal.doc_id("CN", laws[1][0])


def test_only_a_statutes_own_text_counts_as_one_in_the_list_of_the_congress():
    own = ["中华人民共和国外商投资法（2019年3月15日通过）", "中华人民共和国公司法"]
    about = ["关于《中华人民共和国标准化法（修订草案）》的说明", "中华人民共和国刑法修正案（十）",
             "中华人民共和国数据安全法（草案）"]
    assert all(P._STATUTE.match(t) for t in own) and not any(P._STATUTE.match(t) for t in about)


def test_a_page_of_the_database_of_regulations():
    html = """<input id="law-total" type="hidden" value="603" /><ul>
      <li class="list-item"><div class="title"><span><a
        href="https://xzfg.moj.gov.cn/front/law/detail?LawID=7">中华人民共和国电信条例</a></span></div>
        <ul class="info-list"><li>\n 2016-02-06公布\n</li><li>2016-02-06施行</li></ul></li></ul>"""
    assert adapter_cn_regulations.parse_rows(html) == [
        ["https://xzfg.moj.gov.cn/front/law/detail?LawID=7", "中华人民共和国电信条例", "2016-02-06"]]
    assert adapter_cn_regulations._TOTAL.search(html).group(1) == "603"


# ── the collection asks once more for a law it did not get ──────────────────────────────────

def test_a_law_not_received_is_asked_for_once_more_at_the_end(monkeypatch, tmp_path):
    sys.path.insert(0, "tools")
    import collect_laws as C
    docs = [_doc(Economy.SG, f"https://x/{n}", n) for n in ("lost", "late", "good")]
    asked, slept = [], []

    def read(d, ocr):
        asked.append(d.title)
        ok = d.title == "good" or (d.title == "late" and asked.count("late") == 2)
        d.split_state = "units" if ok else "not received"
        return "text" * ok, False, []
    monkeypatch.setattr(C, "discover", lambda *a, **k: (docs, {}))
    monkeypatch.setattr(C, "read", read)
    monkeypatch.setattr(C.time, "sleep", slept.append)
    monkeypatch.setattr("backend.providers.get_ocr_provider", lambda **k: None)
    assert C.main(["--economy", "SG", "--pillar", "4", "--out", str(tmp_path)]) == 0
    assert asked == ["lost", "late", "good", "lost", "late"] and slept == [C.RETRY_WAIT_S]
    text = (tmp_path / "SG_laws.csv").read_text(encoding="utf-8-sig")
    assert text.count("not received") == 1 and text.count("units") == 3    # header, good, late


# ── Thailand: a word that is in every law ───────────────────────────────────────────────────

@pytest.mark.parametrize("pillar,rows,full", [(4, 250, False), (4, 12, True), (7, 250, True)])
def test_a_word_found_in_hundreds_of_thai_laws_counts_for_little(monkeypatch, pillar, rows, full):
    from backend.pipeline import adapter_thailand as T
    seen = {}
    monkeypatch.setattr(T, "_vocabulary", lambda i: ([], ["ผู้ให้บริการ"]))
    monkeypatch.setattr(T, "_search", lambda *a: [{"table_of_law_id": n} for n in range(rows)])
    monkeypatch.setattr(T, "rank_families", lambda r, t, hits: seen.update(hits) or [])
    monkeypatch.setattr(T.robots, "allowed", lambda *a, **k: (True, ""))
    T.search_th_law(None, {"api_base": "https://x", "api_key": "k"}, "", Economy.TH,
                    indicators_of([pillar]), lambda m: None)
    assert (seen[0] == 1) is full
    assert full or seen[0] == pytest.approx(T.BODY_ROWS_FULL / rows)


# ── a portal that fails here costs the additions, never the run ─────────────────────────────

def test_a_portal_that_does_not_answer_leaves_what_the_search_found(monkeypatch):
    def down(_ctx):
        raise ConnectionError("no answer")
    monkeypatch.setitem(P._PORTALS, "SG", down)
    said: list[str] = []
    assert P.add(Economy.SG, [], indicators_of([4]), ["found"], None, said.append) == ["found"]
    assert any(s.startswith("[error]") for s in said)


def test_the_list_of_regulations_unanswered_and_never_kept_is_empty(monkeypatch):
    monkeypatch.setattr(adapter_cn_regulations.G, "_load", lambda _f: {})
    monkeypatch.setattr("backend.pipeline.adapter_regulator_listing._Pacer",
                        lambda _s: NS(get=lambda *a, **k: None))
    assert adapter_cn_regulations.rows(None, lambda _m: None) == []
