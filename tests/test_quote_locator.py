"""The locator behind "Check the quote": exact, normalised, approximate, not found — in scripts
that do not separate words with spaces. All text here is invented."""
from frontend import quote_locator as ql

LAW_EN = (
    "PART 3\nSection 25. Retention\n"
    "An organisation shall cease to retain its documents containing personal data as soon as "
    "it is reasonable to assume that the purpose is no longer being served.\n"
    "Section 26. Transfer of personal data outside the country\n"
    "(1) An organisation must not transfer any personal data to a country or territory outside "
    "the country except in accordance with requirements prescribed under this Act.\n"
)

LAW_ZH = (
    "第十四条\n基于个人同意处理个人信息的，该同意应当由个人在充分知情的前提下自愿、明确作出。\n"
    "第十五条\n基于个人同意处理个人信息的，个人有权撤回其同意。个人信息处理者应当提供便捷的撤回同意的方式。\n"
    "第十六条\n个人信息处理者不得以个人不同意处理其个人信息为由，拒绝提供产品或者服务。\n"
)

LAW_TH = (
    "มาตรา ๒๗\nผู้ควบคุมข้อมูลส่วนบุคคลต้องไม่ส่งข้อมูลส่วนบุคคลไปยังต่างประเทศ"
    "เว้นแต่ประเทศปลายทางมีมาตรฐานการคุ้มครองข้อมูลที่เพียงพอ\n"
    "มาตรา ๒๘\nการเก็บรวบรวมข้อมูลต้องได้รับความยินยอมจากเจ้าของข้อมูล\n"
)


def test_exact():
    snip = "An organisation must not transfer any personal data to a country"
    m = ql.locate(snip, LAW_EN)
    assert m.status == "exact" and m.found
    assert LAW_EN[m.start:m.end] == snip and m.occurrences == 1


def test_normalised_spacing_quotes_case_and_line_breaks():
    snip = "AN ORGANISATION  must not\ntransfer any personal-data to a country"
    m = ql.locate(snip, LAW_EN)
    assert m.status == "normalised" and m.found
    assert LAW_EN[m.start:m.end].startswith("An organisation must not transfer")
    assert LAW_EN[m.start:m.end].endswith("country")


def test_normalised_full_width_and_chinese_punctuation():
    # full-width comma replaced by an ASCII one and a space added — no word boundaries involved
    snip = "基于个人同意处理个人信息的, 个人有权撤回其同意"
    m = ql.locate(snip, LAW_ZH)
    assert m.status == "normalised"
    assert LAW_ZH[m.start:m.end] == "基于个人同意处理个人信息的，个人有权撤回其同意"


def test_cjk_exact_and_heading_above():
    snip = "个人有权撤回其同意。个人信息处理者应当提供便捷的撤回同意的方式。"
    m = ql.locate(snip, LAW_ZH)
    assert m.status == "exact"
    h = ql.heading_before(LAW_ZH, m.start, "第十五条")
    assert h and LAW_ZH[h[0]:h[1]] == "第十五条"


def test_cjk_approximate_is_labelled_approximate():
    # two characters changed and one clause dropped: not the quote, but clearly that passage
    snip = "基于个人同意处理个人资料的，个人有权撤销其同意。个人信息处理者应当提供便捷的撤回同意的方式。"
    m = ql.locate(snip, LAW_ZH)
    assert m.status == "approximate" and not m.found
    assert ql.FUZZY_MIN <= m.score < 1.0
    assert "撤回同意的方式" in LAW_ZH[m.start:m.end]
    assert m.start >= LAW_ZH.index("第十五条")


def test_thai_without_spaces_exact_normalised_and_fuzzy():
    exact = "ผู้ควบคุมข้อมูลส่วนบุคคลต้องไม่ส่งข้อมูลส่วนบุคคลไปยังต่างประเทศ"
    assert ql.locate(exact, LAW_TH).status == "exact"
    # same characters, a space inserted mid-phrase: the combining vowel/tone marks must survive
    spaced = "ผู้ควบคุมข้อมูลส่วนบุคคล ต้องไม่ส่งข้อมูลส่วนบุคคล ไปยังต่างประเทศ"
    m = ql.locate(spaced, LAW_TH)
    assert m.status == "normalised" and LAW_TH[m.start:m.end] == exact
    # a few characters off
    near = "ผู้ควบคุมข้อมูลส่วนบุคคลจะต้องไม่ส่งข้อมูลส่วนบุคคลไปยังต่างประเทศเว้นแต่ประเทศปลายทาง"
    m = ql.locate(near, LAW_TH)
    assert m.status == "approximate"
    assert "ต่างประเทศ" in LAW_TH[m.start:m.end]


def test_not_found_says_so():
    snip = "Every licensee shall keep all subscriber records on servers located in the territory."
    m = ql.locate(snip, LAW_EN)
    assert m.status == "not_found" and m.start is None and not m.found
    assert ql.locate("全部数据必须存储在境内的服务器上，未经批准不得出境。", LAW_ZH).status == "not_found"


def test_short_snippet_never_fuzzy():
    assert ql.locate("Section 99", LAW_EN).status == "not_found"


def test_empty_inputs():
    assert ql.locate("", LAW_EN).status == "not_found"
    assert ql.locate("anything", "").status == "not_found"


def test_page_marks_removed_and_counted():
    raw = "\x0c1\x0c\nFirst page text.\n\n\x0c2\x0c\nThe quoted sentence is here."
    text, pages = ql.prepare_text(raw)
    assert "\x0c" not in text
    m = ql.locate("The quoted sentence is here.", text)
    assert m.status == "exact" and ql.page_at(pages, m.start) == 2


def test_segments_window_and_highlight():
    body = ("line\n" * 5000) + "THE QUOTE\n" + ("tail\n" * 5000)
    m = ql.locate("THE QUOTE", body)
    seg = ql.segments(body, m, window=1000)
    assert seg["cut_before"] and seg["cut_after"]
    marks = [s for s in seg["segments"] if s["k"] == "m"]
    assert marks == [{"k": "m", "t": "THE QUOTE"}]
    whole = ql.segments(body, m, window=None)
    assert not whole["cut_before"] and not whole["cut_after"]
    assert "".join(s["t"] for s in whole["segments"]) == body


def test_table_of_contents_does_not_capture_the_vote():
    # The section title appears in the contents at the front and the body far below. The quote
    # (title + body, one word changed) must be placed at the body, not in the contents.
    toc = "".join(f"{i} Principle {i}—heading about personal information ........ {i * 3}\n"
                  for i in range(1, 400))
    filler = "".join(f"Clause {i}. Some unrelated provision text about records and entities.\n"
                     for i in range(3000))
    body = ("11 Principle 11—heading about personal information\n"
            "11.1 If an entity holds personal information, the entity must take such steps as "
            "are reasonable in the circumstances to protect the information from misuse.\n")
    law = toc + filler + body + filler
    snip = ("11 Principle 11—heading about personal information\n11.1 If an entity holds "
            "personal information, the entity must take all steps as are reasonable in the "
            "circumstances to protect the information from misuse.")
    m = ql.locate(snip, law)
    assert m.status == "approximate"
    assert m.start >= len(toc) + len(filler) - 5


def test_long_statute_is_fast_enough():
    import time
    body = LAW_EN * 3000                          # ~1 million characters
    snip = "An organisation must not transfer any personal info to a country or territory beyond"
    t = time.perf_counter()
    m = ql.locate(snip, body)
    assert m.status == "approximate"
    assert time.perf_counter() - t < 10


def test_the_heading_mark_never_reaches_the_screen():
    text, pages = ql.prepare_text("\x0c4\x0c\n\x1e12 Outline\nText.")
    assert text == "12 Outline\nText." and pages == [(0, 4)]
