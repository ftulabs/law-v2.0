"""Law-identity rules (backend/eval/law_identity.py) and how the stage ledger routes them.

Every name, number and URL below is INVENTED, shaped like the real citations each rule exists
for. Nothing is copied from the benchmark (a private repository) or from any answer key.
"""
from __future__ import annotations

import pytest

from backend.eval import law_identity as li
from backend.eval.gold_items import GoldItem, alias_key
from tools import stage_ledger as sl


def _nk(name, extra_years=frozenset()):
    keys = li.name_keys([name], extra_years)
    assert keys, name
    return keys[0]


def _match(a, b) -> bool:
    return any(li.names_match(x, y) for x in li.name_keys([a]) for y in li.name_keys([b]))


# ─────────────────────────── digits, years, Thai text ───────────────────────────
def test_fold_digits_any_script():
    assert li.fold_digits("พ.ศ. ๒๕๕๐") == "พ.ศ. 2550"
    assert li.fold_digits("२०१९ ２０１９") == "2019 2019"


def test_years_buddhist_era_and_gregorian_agree():
    assert li.years("พระราชบัญญัติทดสอบ พ.ศ. ๒๕๕๐") == {2007}
    assert li.years("Testing Act B.E.2550") == {2007}
    assert li.years("Testing Act 2007") == {2007}
    assert li.years("Federal Law of 03.04.2005 No. 9-FZ") == {2005}
    assert li.years("Order 123456789") == frozenset()            # digits inside a number


def test_name_key_keeps_thai_marks():
    # linkage._norm turned every vowel/tone mark into a space; here they survive
    k = li.name_key("พระราชบัญญัติทดสอบ พ.ศ. ๒๕๕๐")
    assert "ั" in k and "ญ" in k and " " not in k and "2550" not in k


def test_name_key_thai_typing_variants_fold():
    assert li.name_key("ประกาศธนาคารเเห่งชาติ") == li.name_key("ประกาศธนาคารแห่งชาติ")
    assert li.name_key("การดําเนินงาน") == li.name_key("การดำเนินงาน")


def test_name_key_latin_matches_linkage_norm():
    from backend.eval.linkage import _norm
    for n in ("Data Shield Act 2001", "Kod Tata Amalan Perlindungan Data Peribadi"):
        assert li.norm_name(n) == _norm(n)


# ─────────────────────────── variants and kinds ───────────────────────────
def test_bilingual_name_splits_into_its_two_names():
    v = li.name_variants("Testing Act B.E.2550 (พระราชบัญญัติทดสอบ พ.ศ. 2550)")
    assert v == ["Testing Act B.E.2550", "พระราชบัญญัติทดสอบ พ.ศ. 2550"]
    v = li.name_variants("Data Rules of the Republic《数据规则法》")
    assert v == ["Data Rules of the Republic", "数据规则法"]


def test_nested_brackets_stay_one_segment():
    v = li.name_variants("Notice of the Board (ประกาศคณะกรรมการ (กทด.) เรื่อง ทดสอบ)")
    assert v[1] == "ประกาศคณะกรรมการ (กทด.) เรื่อง ทดสอบ"


def test_latin_qualifier_and_quoted_native_title_are_not_split():
    assert li.name_variants("Data Shield (Amendment) Act 2009") == \
        ["Data Shield (Amendment) Act 2009"]
    # a native title quoting another title — the decision amending X — is ONE name
    t = "委员会关于修改《数据规则法》的决定"
    assert li.name_variants(t) == [t]


@pytest.mark.parametrize("name,kind", [
    ("Data Shield Act 2001", "act"),
    ("Data Shield (Reporting and Records) Rules 2011", "rules"),
    ("Data Shield Code of Practice for Lenders", "code_of_practice"),
    ("Criminal Process Code 2001", "act"),
    ("Data Shield Standard 2015", "standard"),
    ("Notification of the Board regarding Logs", "notification"),
    ("Master Direction on Data Shield", "direction"),
    ("Regulation of the Minister of Things No. 4 on Stuff 2019", "regulation"),
    ("数据规则管理办法", "measures"),
    ("数据规则法", "act"),
    ("委员会关于修改《数据规则法》的决定", "decision"),
    ("พระราชบัญญัติทดสอบ พ.ศ. 2550", "act"),
    ("ประกาศคณะกรรมการทดสอบ เรื่อง ทดสอบ", "notification"),
    ("ТЕСТИЙН ТУХАЙ", None),
])
def test_instrument_kind(name, kind):
    assert li.instrument_kind(name) == kind


def test_is_amending():
    assert li.is_amending("Data Shield (Amendment) Act 2009")
    assert li.is_amending("Undang-undang Nomor 9 Tahun 2010 — Perubahan atas Undang-Undang X")
    assert li.is_amending("委员会关于修改《数据规则法》的决定")
    assert not li.is_amending("Data Shield Act 2001")


# ─────────────────────────── name containment and its guards ───────────────────────────
def test_equal_and_covering_names_match():
    assert _match("Data Shield Act 2001", "DATA SHIELD ACT 2001")
    assert _match("Data Shield Act (Act 777) 2001", "DATA SHIELD ACT 2001")   # act no. written out
    assert _match("พระราชบัญญัติทดสอบ พ.ศ. ๒๕๕๐", "Testing Act B.E.2550 (พระราชบัญญัติ ทดสอบ พ.ศ.2550)")


def test_year_conflict_blocks():
    # same words, different Acts: "Signals Act 1997" vs "Signals (Tapping) Act 1979"
    assert not _match("Signals Act 1997", "Signals Act 1979")
    assert not _match("Signals Act 1997", "Signals (Tapping) Act 1979")


def test_kind_conflict_blocks_parent_act_against_its_instruments():
    assert not _match("Data Shield (Reporting and Records) Rules 2011", "Data Shield Act 2001")
    assert not _match("Data Shield Code of Practice for Lenders", "Data Shield Act")
    assert not _match("Data Shield Standard", "Data Shield Act")
    assert not _match("ประกาศคณะกรรมการทดสอบ เรื่อง เกณฑ์ตามพระราชบัญญัติทดสอบ",
                      "พระราชบัญญัติทดสอบ")


def test_amending_instrument_is_not_the_principal_one():
    assert not _match("Data Shield (Amendment) Act 2009", "Data Shield Act 2009")
    assert _match("Data Shield (Amendment) Bill (Act A999) 2024",
                  "DATA SHIELD (AMENDMENT) ACT 2024")
    assert not _match("数据规则法", "委员会关于修改《数据规则法》的决定")


def test_low_coverage_containment_blocks():
    assert not _match("Holdings Act 1967", "Finance Holdings Act 1967")


def test_extra_years_attach_to_a_title_without_one():
    a = _nk("Testing Statute 2001")
    b = _nk("Testing Statute", frozenset({1999}))
    assert not li.names_match(a, b)
    assert li.names_match(a, _nk("Testing Statute", frozenset({2001})))


# ─────────────────────────── numbers ───────────────────────────
def test_number_keys_carry_their_year():
    assert ("77-FZ", 2003) in li.number_keys("Федеральный закон от 01.02.2003 № 77-ФЗ")
    assert ("77-FZ", 2003) in li.number_keys("Federal Law No. 77-FZ of 1 February 2003")
    assert ("77-FZ", None) in li.number_keys("Federal Law No. 77-FZ On Testing")
    assert ("9/ABC.01/2021", 2021) in li.number_keys("Rule No. 9/ABC.01/2021")
    assert li.number_keys("71") == set() and li.number_keys("dated 2020-07-01") == set()


def test_numbers_need_matching_years_when_both_written():
    a = li.number_keys("Federal Law No. 77-FZ of 1 February 2003")
    assert li.numbers_match(a, li.number_keys("от 01.02.2003 № 77-ФЗ"))
    assert not li.numbers_match(a, li.number_keys("от 05.05.2011 № 77-ФЗ"))
    assert li.numbers_match(li.number_keys("No. 77-FZ"), li.number_keys("от 05.05.2011 № 77-ФЗ"))


def test_act_numbers_are_never_years():
    assert li.act_numbers(["Data Shield Act (Act 777) 2001"]) == {"777"}
    assert li.act_numbers(["Data Shield Act 2001"]) == set()
    assert li.act_numbers(["Data Shield (Amendment) Act A999"]) == {"A999"}


def test_title_head_drops_the_subject():
    assert li.title_head("Undang-undang (UU) No. 9 Tahun 2010 — Perubahan Atas UU Nomor 3 "
                         "Tahun 2001") == "Undang-undang (UU) No. 9 Tahun 2010"
    assert li.title_head('Federal Law No. 77-FZ "On Amending Law No. 12-FZ"') == \
        "Federal Law No. 77-FZ "


# ─────────────────────────── Indonesian instruments ───────────────────────────
@pytest.mark.parametrize("en,native", [
    ("Law No. 9 of 2010 on Testing", "Undang-undang (UU) Nomor 9 Tahun 2010 — Pengujian"),
    ("Omnibus Testing Law No.9 2010", "Undang-undang (UU) Nomor 9 Tahun 2010 — Pengujian"),
    ("Government Regulation No. 7 on Testing Systems 2001",
     "Peraturan Pemerintah (PP) No. 7 Tahun 2001 — Sistem Pengujian"),
    ("Regulation of the Government of the Republic of Indonesia No.7 on Testing 2001",
     "Peraturan Pemerintah (PP) Nomor 7 Tahun 2001 — Pengujian"),
    ("Presidential Regulation No.12 on a Testing Agency 2015",
     "Peraturan Presiden (PERPRES) Nomor 12 Tahun 2015 — Badan Pengujian"),
    ("Regulation of the Minister of Communication and Informatics No.3 on Tests 2018",
     "Peraturan Menteri Komunikasi dan Informatika Nomor 3 Tahun 2018 — Pengujian"),
    ("Regulation of Financial Services Authority No.6/POJK.02/2019 on Tests",
     "Peraturan OJK Nomor 6/POJK.02/2019 tentang Pengujian"),
    ("Bank Indonesia Regulation No. 14/9/PBI/2012 on Tests",
     "Peraturan Bank Indonesia Nomor 14/9/PBI/2012 tentang Pengujian"),
])
def test_id_instrument_key_both_languages(en, native):
    k = li.id_instrument_key(en)
    assert k and k == li.id_instrument_key(native)


def test_id_instrument_key_guards():
    law = li.id_instrument_key("Undang-undang (UU) Nomor 9 Tahun 2010 — Pengujian")
    # same number, different year / different type → different instruments
    assert li.id_instrument_key("Law No.9 on Other Matters 2004") != law
    assert li.id_instrument_key("Government Regulation No. 9 of 2010") != law
    # a ministerial regulation without its ministry is not identifiable
    assert li.id_instrument_key("Ministerial Regulation No. 3 of 2018") is None
    assert li.id_instrument_key("Peraturan Menteri Kesehatan Nomor 3 Tahun 2018") != \
        li.id_instrument_key("Peraturan Menteri Komunikasi dan Informatika Nomor 3 Tahun 2018")
    # no year anywhere → no key; a referenced law's year is not the instrument's
    assert li.id_instrument_key("Law No. 9 on Testing") is None
    assert li.id_instrument_key("Government Regulation No. 5 implementing Law No. 3 of 2001 "
                                "on Tests") != li.id_instrument_key(
        "Peraturan Pemerintah (PP) Nomor 5 Tahun 1999 — Pengujian")


# ─────────────────────────── URLs ───────────────────────────
def test_url_keys_drop_year_and_partial_token_ids():
    k = li.url_identity_keys("https://www.regulator.example/uploads/2024/08/guide.pdf")
    assert not any(x.endswith("#2024") or x.endswith("#8") for x in k)
    k = li.url_identity_keys("https://statutes.example/Act/TSA2010")
    assert k == {"statutes.example/act/tsa2010"}
    k = li.url_identity_keys("https://laws.example/Details/C2021A00098")
    assert not any("#" in x for x in k)
    k = li.url_identity_keys("https://gazette.example/2024/issue_7/202409/content_123456.html")
    assert not any(x.endswith("#202409") for x in k)


def test_url_keys_query_identity_and_handles():
    a = li.url_identity_keys("https://laws.example/mn/detail?lawId=123456")
    b = li.url_identity_keys("https://laws.example/mn/detail?lawId=987654")
    assert not (a & b)                                     # bare "/detail" path not emitted
    assert "laws.example#123456" in a
    h = li.url_identity_keys("https://repo.example/handle/123456789/4242")
    assert "repo.example#4242" in h
    t = li.url_identity_keys("https://laws.example/Details/55555/law-9?utm_source=x")
    assert "laws.example/details/55555/law-9" in t and "laws.example#55555" in t
    w = li.url_identity_keys("https://web.archive.org/web/2025/https://laws.example/x?id=77")
    assert "laws.example#77" in w


def test_url_slug_name():
    assert li.url_slug_name("https://reg.example/en/code-of-practice-for-the-test-sector/") == \
        "code of practice for the test sector"
    assert li.url_slug_name("https://laws.example/Details/55555/uu-no-9-tahun-2010") is None
    assert li.url_slug_name("https://laws.example/doc.pdf") is None


def test_alias_key_is_spacing_and_case_insensitive():
    assert alias_key("Law No.9 on Testing") == alias_key("law no. 9 on  testing")


# ─────────────────────────── the ledger's routing ───────────────────────────
def _item(names, econ="XX", nums=(), urls=()):
    return GoldItem(item_id="t", source="test", split="dev", economy=econ, pillar=6,
                    indicator_id="P6-I4", level="law", law_names=list(names),
                    law_numbers=list(nums), urls=list(urls))


def test_ledger_indonesian_instrument_route_and_veto():
    k = sl.gold_key(_item(["Omnibus Testing Law No.9 2010"], econ="ID"))
    doc = sl._ident(["Undang-undang (UU) Nomor 9 Tahun 2010 — Pengujian"], econ="ID")
    assert sl.same_law(k, doc) == "instrument"
    other = sl._ident(["Undang-undang (UU) Nomor 9 Tahun 2004 — Lain"], econ="ID")
    assert sl.same_law(k, other) == ""
    # outside Indonesia the vocabulary does not apply
    assert sl.same_law(sl.gold_key(_item(["Omnibus Testing Law No.9 2010"])),
                       sl._ident(["Undang-undang (UU) Nomor 9 Tahun 2010"])) == ""


def test_ledger_number_from_field_not_from_a_title_reference():
    k = sl.gold_key(_item(['Federal Law No. 77-FZ "On Testing"']))
    # an order whose TITLE mentions 77-FZ is not 77-FZ
    order = sl._ident(["Об утверждении порядка по статье 5 Федерального закона от 01.02.2003 "
                       "№ 77-ФЗ"], ["Приказ ведомства от 01.01.2020 № 55"])
    assert sl.same_law(k, order) == ""
    law = sl._ident(["О тестировании"], ["Федеральный закон от 01.02.2003 № 77-ФЗ"])
    assert sl.same_law(k, law) == "number"
    k2 = sl.gold_key(_item(["Federal Law No. 77-FZ of 1 February 2003"]))
    same_no_other_year = sl._ident(["О другом"], ["Федеральный закон от 09.09.2011 № 77-ФЗ"])
    assert sl.same_law(k2, same_no_other_year) == ""


def test_ledger_act_number_field():
    k = sl.gold_key(_item(["Widget Tax Act (Act 777) 2018"]))
    assert sl.same_law(k, sl._ident(["WIDGET TAXES ACT 2018"], ["777"])) == "act_no"
    # "Act 2018" is a year, not an act number: two Acts of 2018 do not meet on it
    k = sl.gold_key(_item(["Data Shield Act 2018"]))
    assert sl.same_law(k, sl._ident(["Tunnels Act 2018"])) == ""


def test_ledger_url_slug_as_name():
    k = sl.gold_key(_item(["Code of Practice for Licensees under the Signals Act"],
                          urls=["https://reg.example/en/code-of-practice-for-the-signals-sector/"]))
    assert sl.same_law(k, sl._ident(["Code of Practice For the Signals Sector"])) == "name"


# ─────────────────────────── institutional abbreviations ───────────────────────────
_BODY = {"กทด": "คณะกรรมการทดสอบแห่งชาติ", "สกทด": "สำนักงานคณะกรรมการทดสอบแห่งชาติ"}


def test_expand_institutions():
    ex = lambda t: li.expand_institutions(t, _BODY)  # noqa: E731
    full = "ประกาศคณะกรรมการทดสอบแห่งชาติ เรื่อง ทดสอบ"
    assert ex("ประกาศกทด. เรื่อง ทดสอบ") == full
    assert li.norm_name(ex("ประกาศ กทด. เรื่อง ทดสอบ")).replace(" ", "") == full.replace(" ", "")
    # the longer body is not the shorter one with a letter in front
    assert ex("ประกาศ สกทด. เรื่อง ก").count("สำนักงานคณะกรรมการ") == 1
    # a title that introduces its own abbreviation names the body once
    assert ex("คณะกรรมการทดสอบแห่งชาติ (กทด.) เรื่อง ก").count("คณะกรรมการ") == 1
    # letters inside another word are not an abbreviation
    assert ex("บทกทดลอง") == "บทกทดลอง" and ex("กทดลอง") == "กทดลอง"
    assert ex("Testing Act 2007") == "Testing Act 2007"


def test_abbreviated_listing_title_matches_the_full_citation(monkeypatch):
    listing = "ประกาศ กทด. เรื่อง เกณฑ์การเก็บบันทึกข้อมูล พ.ศ. 2560"
    cited = "ประกาศคณะกรรมการทดสอบแห่งชาติ เรื่อง เกณฑ์การเก็บบันทึกข้อมูล พ.ศ. ๒๕๖๐"
    assert not _match(listing, cited)
    monkeypatch.setattr(li, "INSTITUTION_ABBREVIATIONS", _BODY)
    assert _match(listing, cited)
    # the same body's notice on another subject is still another instrument
    assert not _match("ประกาศ กทด. เรื่อง ค่าธรรมเนียม", cited)


def test_a_citations_own_link_names_the_instrument_when_its_written_number_is_wrong():
    from tools.stage_ledger import _ident, gold_key, same_law
    page = "https://portal.example.id/Details/7/perpres-no-7-tahun-2015"
    it = _item(["Presidential Regulation No. 9 of 2015"], econ="ID", urls=[page])
    here = _ident(["Peraturan Presiden (PERPRES) Nomor 7 Tahun 2015 — Pelabuhan"], econ="ID")
    other = _ident(["Peraturan Presiden (PERPRES) Nomor 8 Tahun 2015 — Pelabuhan"], econ="ID")
    assert same_law(gold_key(it), here) == "instrument"
    assert same_law(gold_key(it), other) == ""
    # Two pages: the citation does not say which one it means, so its links decide nothing.
    two = _item(["Presidential Regulation No. 9 of 2015"], econ="ID",
                urls=[page, "https://portal.example.id/Details/8/perpres-no-8-tahun-2015"])
    assert same_law(gold_key(two), here) == ""


def test_an_abbreviated_indian_regulator_is_its_full_name():
    assert li.expand_institutions("IFSCA (Harbour) Regulations, 2021").startswith(
        "International Financial Services Centres Authority")
    assert li.expand_institutions("The BURBIA Act") == "The BURBIA Act"      # not R-B-I inside a word


def test_the_ministry_written_before_a_name_is_not_part_of_it():
    cited = ["Government of Exampleland, Ministry of Ports and Harbours, National Harbour "
             "Lighting Policy 2013"]
    k = sl.gold_key(_item(cited))
    assert sl.same_law(k, sl._ident(["National Harbour Lighting Policy-2013 (NHLP-2013)"])) == "name"
    assert sl.same_law(k, sl._ident(["National Harbour Dredging Policy 2013"])) == ""
    # an authority's name IS part of its regulations' names
    assert li.without_issuer("Harbour Authority of Exampleland (Pilots) Regulations, 2015") is None


def test_the_print_of_a_text_is_not_part_of_its_name():
    match = lambda a, b: any(li.names_match(x, y) for x in li.name_keys([a])  # noqa: E731
                             for y in li.name_keys([b]))
    assert match("Harbour Dues Regulations 2021",
                 "Harbour Dues Regulations, 2021, as amended up to September 10, 2026")
    assert match("Harbour Handbook on Conduct of Business Directions 2023",
                 "The Harbour Handbook COB Directions v6.0")
    assert not match("Harbour Handbook on Conduct of Business Directions 2023",
                     "The Harbour Handbook GEN Directions v5.0")
    assert match("Harbour (Guidelines for Café) Rules 2011", "Harbour (Guidelines for Cafe Rules) Rules, 2011")
    assert not match("Harbour Dues Regulations 2021", "Harbour Dues (Amendment) Regulations, 2021")
