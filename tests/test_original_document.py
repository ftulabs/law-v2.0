"""Checking a quote on the ORIGINAL document: where it is on a published PDF page or web page,
what is stripped from a stored page before it is shown, what is said when there is no original,
and the copy of the cited file that is kept with the results. All law text here is invented."""
import hashlib
from types import SimpleNamespace

import pytest

from backend.export import source_file, source_text
from frontend import original, original_html, original_pdf


# ── a small PDF written by hand, so no PDF-writing package is needed ───────────────────
def make_pdf(pages: list[list[str]], rotate: int = 0) -> bytes:
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for lines in pages:
        esc = [ln.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)") for ln in lines]
        body = "BT /F1 12 Tf 14 TL 72 760 Td " + " ".join(f"({ln}) Tj T*" for ln in esc) + " ET"
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Rotate {rotate} "
                    f"/Contents {len(objs)} 0 R /Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, at = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{a:010d} 00000 n \n" for a in at)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return out.encode("latin-1")


HEAD = "Widgets Act 1999"
P1 = [HEAD, "1 Short title", "This Act is the Widgets Act.", "2 Records",
      "A keeper of widgets must record every sale of a widget in the", "register kept at the shop"]
P2 = [HEAD, "and must keep the record for six years after the sale of", "that widget.", "3 Offence",
      "A person who does not comply commits an offence."]
P3 = [HEAD, "4 Regulations", "The Minister may make regulations about widgets."]
QUOTE = ("A keeper of widgets must record every sale of a widget in the register kept at the shop "
         "and must keep the record for six years after the sale of that widget.")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from backend.config import settings
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    monkeypatch.setattr(settings, "output_dir", str(tmp_path / "out"))
    return tmp_path


def _put(body: bytes, ext: str):
    from backend.config import settings
    p = settings.cache_path / f"{hashlib.sha256(body).hexdigest()[:16]}.{ext}"
    p.write_bytes(body)
    return p


def _m(snippet, path=None, **kw):
    base = dict(mapping_id="m1", economy="AU", law_name="Widgets Act 1999", article_section="2",
                source_url="https://example.gov/law", verbatim_snippet=snippet,
                source_pdf_path=str(path) if path else None, location_ref="", indicator_id="P7-I3")
    return SimpleNamespace(**{**base, **kw})


# ── PDF ────────────────────────────────────────────────────────────────────────────────
def test_a_quote_over_a_line_break_is_marked_on_both_lines(store):
    path = _put(make_pdf([P1, P2, P3]), "pdf")
    a = original.load(_m("must record every sale of a widget in the register kept", path))
    assert a["kind"] == "pdf" and a["status"] == "exact" and a["open"] == 1 and a["pages"] == 3
    assert list(a["marks"]) == [1] and len(a["marks"][1]) == 2
    (l1, t1, w1, h1), (l2, t2, w2, h2) = a["marks"][1]
    assert t2 > t1 and w1 > w2 and all(0 <= v <= 1 for r in a["marks"][1] for v in r)
    # line 5 of the page: baseline 760 - 4*14 from the bottom of an 842-point page
    assert t1 * 842 == pytest.approx(842 - 704 - 9, abs=4)
    assert "word for word on page 1" in a["detail"]


def test_a_quote_over_a_page_break_is_marked_on_both_pages(store):
    path = _put(make_pdf([P1, P2, P3]), "pdf")
    a = original.load(_m(QUOTE, path))
    assert a["status"] == "exact" and sorted(a["marks"]) == [1, 2] and a["open"] == 1
    assert "pages 1 and 2" in a["detail"] and "page break" in a["detail"]
    # the running header at the top of page 2 is not part of the quote and is not marked
    header_bottom = (842 - 760 + 3) / 842
    assert min(t for _l, t, _w, _h in a["marks"][2]) > header_bottom - 0.005


def test_every_part_of_a_quote_on_one_page_is_marked(store):
    """Three parts of one quote on one page once left only the last part's marks."""
    page = ["Overview of the widgets", "a line that the quote does not have", "the second line of the quote here",
            "another line it does not have", "the third line of the quote here"]
    a = original.load(_m("\n".join(page[::2]), _put(make_pdf([page]), "pdf")))
    assert a["status"] == "approximate" and len(a["marks"][1]) == 3
    assert "a line that the quote does not have" in a["detail"]


def test_words_left_out_at_a_page_break_are_not_called_a_match():
    """The skipped text is a sentence of the law, not a header: said to be approximate."""
    pages = ["Head\nA keeper of widgets must record every sale of a widget\nunless the sale is exempt",
             "Head\nand must keep the record for six years after the sale", "Head\nOther text here"]
    q = "A keeper of widgets must record every sale of a widget and must keep the record for six years after the sale"
    assert original_pdf.locate_pages(q, 3, pages.__getitem__)["status"] == "approximate"
    pages[0] = pages[0].replace("unless the sale is exempt", "17")            # a page number
    assert original_pdf.locate_pages(q, 3, pages.__getitem__)["status"] == "exact"


def test_hyphen_spacing_and_punctuation_are_reported_for_what_they_are():
    pages = ["The con\ufffe\nsent of the person,  in writing."]
    assert original_pdf.locate_pages("The consent of the person, in writing.", 1,
                                     pages.__getitem__)["status"] == "exact"
    assert original_pdf.locate_pages("The consent of the person in writing", 1,
                                     pages.__getitem__)["status"] == "normalised"


def test_the_hinted_page_wins_when_the_words_occur_twice():
    pages = ["Retention of records", "x", "Retention of records and more"]
    assert original_pdf.locate_pages("Retention of records", 3, pages.__getitem__, 2)["pieces"][0][0] == 2
    assert original_pdf.locate_pages("Retention of records", 3, pages.__getitem__)["pieces"][0][0] == 0


def test_a_rotated_page_keeps_the_marks_inside_the_picture(store):
    a = original.load(_m("The Minister may make regulations", _put(make_pdf([P3], 90), "pdf")))
    (l, t, w, h), = a["marks"][1]
    assert h > w and l + w <= 1 and t + h <= 1              # the line runs down the turned page


def test_a_quote_that_is_not_there_draws_nothing(store):
    a = original.load(_m("All data must be held on servers inside the country at all times",
                         _put(make_pdf([P1, P2]), "pdf")))
    assert a["status"] == "not_found" and a["marks"] == {} and a["tone"] == "unmarked"
    assert "nothing is marked" in a["title"]


def test_a_scan_that_cannot_be_read_is_shown_unmarked_and_says_so(store):
    a = original.load(_m("ผู้ควบคุมข้อมูลส่วนบุคคล", _put(make_pdf([[]]), "pdf"), economy="TH"))
    assert a["kind"] == "pdf" and a["scanned"] and a["marks"] == {}
    assert "is a picture" in a["title"] and "extracted text" in a["detail"]


def test_an_ocr_line_is_cut_in_proportion_to_the_quote():
    lines = [["0123456789", 0.1, 0.2, 0.5, 0.02], ["abcde", 0.1, 0.3, 0.5, 0.02]]
    assert original_pdf.line_rects(lines, 5, 12) == [
        [pytest.approx(0.35), 0.2, pytest.approx(0.25), 0.02],
        [pytest.approx(0.1), 0.3, pytest.approx(0.1), 0.02]]


def test_page_image_is_drawn_once_and_kept(store, monkeypatch):
    path = _put(make_pdf([P1, P2]), "pdf")
    first = original_pdf.page_image(str(path), 2)
    assert first[:4] == b"RIFF"
    monkeypatch.setattr(original_pdf, "_ask", lambda *a, **k: 1 / 0)
    assert original_pdf.page_image(str(path), 2) == first


# ── web page ───────────────────────────────────────────────────────────────────────────
HOSTILE = """<html><head><script>alert(1)</script><link rel=stylesheet href=//evil/x.css>
<meta http-equiv=refresh content="0;url=//evil"><style>@import url(//evil)</style></head></html>
<body onload="alert(2)"><form action="//evil"><p onclick=alert(3) style="background:url(//evil/p.png);
text-align:center" class=x>Section 9. A keeper <b>must</b> register.</p></form>
<iframe src="//evil"></iframe><object data=x></object><img src=//evil/i.png onerror=alert(4)>
<svg onload=alert(5)><script>alert(6)</script></svg><a href="javascript:alert(7)">link words</a>
<a href="https://evil/">more</a><input value="typed"><!-- <script>alert(8)</script> -->
<p title="&quot;><script>alert(9)</script>">&lt;script&gt;shown as text&lt;/script&gt;</p></body></html>
<div>Section 10. This stands after the end of the page.</div>"""


def test_text_after_the_closing_tag_is_shown_and_marked():
    """gov.cn puts the article after </html>. The first version located the quote there, said it
    matched, and showed a page without it."""
    out = original_html.build(HOSTILE, "This stands after the end of the page.")
    assert out["status"] == "exact"
    assert '<mark id="quote">This stands after the end of the page.</mark>' in out["html"]


def test_a_quote_that_drops_a_line_is_said_to_leave_words_out():
    page = "Overview\nPart 1 sets out principles on\nprivacy of personal information, including\nopen management."
    got = original_pdf.locate_pages("Overview\nprivacy of personal information, including\nopen management.",
                                    1, lambda _i: page)
    assert got["status"] == "approximate" and got["left_out"] == ["Part 1 sets out principles on"]
    # the dropped line is not inside the marked ranges
    assert "Part 1" not in "".join(page[s:e] for _p, s, e in got["pieces"])
    _tone, title, detail = original.describe("approximate", got["score"], "on page 1", "published PDF",
                                             left_out=got["left_out"])
    assert "leaves out words" in title and "Part 1 sets out principles on" in detail
    got = original_pdf.locate_pages("Overview\nPart 1 sets out principles on\nsecrecy of personal information, including\nopen management.",
                                    1, lambda _i: page)
    assert got["status"] == "approximate" and not got["left_out"]


def test_running_headers_and_amendment_notes_are_not_words_left_out():
    body = ["The keeper must hold a register of widgets [40/2020]\nin the form that is prescribed",
            "and must show it to an inspector on request.", "The keeper may destroy it later."]
    pages = [f"{b}\nWidgets Act 1999 {i + 7}\nSection {i + 1}A" for i, b in enumerate(body)]
    got = original_pdf.locate_pages("The keeper must hold a register of widgets in the form that is "
                                    "prescribed and must show it to an inspector on request.",
                                    3, pages.__getitem__)
    assert got["status"] == "exact" and got["left_out"] == []
    marked = " ".join(pages[p][s:e] for p, s, e in got["pieces"])
    assert "2020" not in marked and "1999" not in marked


def test_a_line_that_repeats_in_the_law_itself_is_still_law():
    """Australia's Acts repeat "(a) a recovery order is in force; and" page after page. Repeating
    does not make it a header, and a quote without it has lost words."""
    fill = "\n".join(f"filler line {c} of the page" for c in "abcdefghij")
    page = f"{fill}\nAn officer may apply if:\n(a) an order is in force; and\n(b) the officer needs a warrant.\n{fill}"
    got = original_pdf.locate_pages("An officer may apply if:\n(b) the officer needs a warrant.", 3,
                                    lambda _i: page, 1)
    assert got["status"] == "approximate" and got["left_out"] == ["(a) an order is in force; and"]


def test_the_sanitiser_removes_everything_that_runs_or_loads():
    out = original_html.build(HOSTILE, "A keeper must register.")
    body = out["html"].split("<body>", 1)[1].lower()
    for bad in ("<script", "onload", "onclick", "onerror", "javascript:", "evil", "<iframe",
                "<object", "<form", "<img", "<svg", "<input", "href", "url(", "<!--", "alert("):
        assert bad not in body, bad
    assert "text-align:center" in body and "link words" in body
    assert "&lt;script&gt;shown as text" in body                      # text stays text
    assert "default-src 'none'" in out["html"].replace("&#x27;", "'")
    # the law stood inside a <form>, after </html>: both are common on government sites
    assert out["status"] == "exact" and body.count("<mark") == 3 and body.count('id="quote"') == 1


def test_the_frame_cannot_run_scripts():
    page = (original_html.__file__.rsplit("original_html", 1)[0]
            + "components/sourcecheck/index.html")
    src = open(page, encoding="utf-8").read()
    assert '"sandbox", "allow-same-origin"' in src and '"allow-scripts' not in src


def test_web_page_states_and_fallbacks(store):
    law = "<html><body><p>" + "Every keeper of widgets keeps a register. " * 12 + "</p></body></html>"
    a = original.load(_m("Every keeper of widgets keeps a register.", _put(law.encode(), "html")))
    assert a["kind"] == "html" and a["status"] == "exact" and "Saved copy" in a["note"]["lead"]
    shell = b"<html><body><app-root></app-root><script>load()</script></body></html>"
    a = original.load(_m("Every keeper", _put(shell, "html")))
    assert a["kind"] is None and a["why"] == original.EMPTY_PAGE


def test_missing_and_unsupported_originals_say_so(store):
    a = original.load(_m("x", store / "cache" / "0123456789abcdef.pdf"))
    assert a == {"kind": None, "why": "The original file is no longer stored; showing the extracted text."}
    a = original.load(_m("x", _put("1.1.Энэ хууль".encode(), "txt")))
    assert a["kind"] is None and "as text, not as a published page" in a["why"]
    assert original.load(_m("x"))["why"] == original.NO_DOCUMENT


def test_a_broken_pdf_falls_back_and_says_so(store):
    a = original.load(_m("x", _put(b"%PDF-1.4 not really", "pdf")))
    assert a["kind"] is None and a["why"].startswith("The original file could not be opened")


@pytest.mark.parametrize("quote,frag", [
    ("Short quote-here, ok", "Short%20quote%2Dhere%2C%20ok"),
    ("(1) A keeper of widgets must record every sale of a widget in the register kept there",
     "%281%29%20A%20keeper%20of%20widgets%20must,widget%20in%20the%20register%20kept%20there"),
    ("个人信息处理者应当提供便捷的方式，不得拒绝。\n国家网信部门负责统筹协调工作，并依法监督管理。",
     "%E4%B8%AA%E4%BA%BA%E4%BF%A1%E6%81%AF%E5%A4%84%E7%90%86%E8%80%85%E5%BA%94%E5%BD%93%E6%8F%90"
     "%E4%BE%9B%E4%BE%BF%E6%8D%B7%E7%9A%84%E6%96%B9%E5%BC%8F,"
     "%E5%B9%B6%E4%BE%9D%E6%B3%95%E7%9B%91%E7%9D%A3%E7%AE%A1%E7%90%86"),
])
def test_text_fragment_link(quote, frag):
    assert original_html.text_fragment_url("https://a.gov/x#s", quote) == f"https://a.gov/x#s:~:text={frag}"


def test_official_link_never_offers_a_script_address():
    assert original.official_link(_m("x", source_url="javascript:alert(1)")) is None
    assert original.official_link(_m("x", source_url="https://a.gov/l.pdf"))[0] == "https://a.gov/l.pdf"


# ── the copy kept with the results ─────────────────────────────────────────────────────
def test_export_keeps_cited_originals_only_and_they_survive_the_cache(store):
    cited, other = _put(make_pdf([P1, P2]), "pdf"), _put(b"<p>read, never cited</p>", "html")
    m = _m("This Act is the Widgets Act.", cited)
    result = SimpleNamespace(meta=SimpleNamespace(documents=[SimpleNamespace(local_path=str(other))]),
                             mappings=[m, m, _m("x")])
    saved = source_file.persist_run(result)
    key = source_text.content_key(str(cited))
    assert saved == {str(cited): f"{key}.pdf"}
    assert [p.name for p in source_file.store_dir().iterdir()] == [f"{key}.pdf"]
    before = (source_file.store_dir() / f"{key}.pdf").stat().st_mtime_ns
    body = cited.read_bytes()
    cited.unlink()
    assert source_file.find(str(cited)).read_bytes() == body
    assert source_file.persist_run(result) == saved          # again, from the copy: nothing rewritten
    assert (source_file.store_dir() / f"{key}.pdf").stat().st_mtime_ns == before
    assert original.load(m)["status"] == "exact"


def test_a_path_from_another_machine_is_found_by_its_name(store):
    p = _put(b"<p>law</p>", "html")
    assert source_file.find(f"/srv/app/data/cache/{p.name}") == p
    assert source_file.find(f"D:\\elsewhere\\data\\cache\\{p.name}") == p


# ── scans: which pages are read ────────────────────────────────────────────────────────
def _scan(n=60):
    pages = [f"Clause {i} opens page {i}\n" + "\n".join(f"line {j} of leaf {i} speaks of widget {i * 31 + j}"
                                                        for j in range(20)) for i in range(n)]
    read = []

    def text(p):
        if p not in read:
            read.append(p)
        return pages[p]
    return pages, read, text


def test_a_scan_is_searched_by_steering_not_by_reading_it_all():
    pages, read, text = _scan()
    quote = "\n".join(pages[37].splitlines()[-3:] + pages[38].splitlines()[:3])
    got = original_pdf._locate_scan(quote, 30, 60, text, "\n".join(pages))      # the row says page 31
    assert got["status"] == "exact" and [p for p, _s, _e in got["pieces"]] == [37, 38]
    assert len(read) <= original_pdf.SCAN_PAGES


def test_a_scan_without_stored_text_is_read_on_three_pages_only():
    pages, read, text = _scan()
    got = original_pdf._locate_scan(pages[31].splitlines()[4], 30, 60, text)
    assert got["status"] == "exact" and got["pieces"][0][0] == 31
    assert original_pdf._locate_scan(pages[50], 30, 60, text)["pieces"] == [] and sorted(read) == [29, 30, 31]


def test_a_quote_longer_than_the_pages_read_says_so_and_opens_where_it_starts():
    pages, read, text = _scan()
    got = original_pdf._locate_scan("\n".join(pages[20:40]), 22, 60, text, "\n".join(pages))
    assert got["too_long"] and got["at"] == 20 and got["pieces"] == []
    assert len(read) <= original_pdf.SCAN_PAGES
    assert "too long" in original.describe("not_found", 0, "", "published PDF", "ocr", too_long=True)[1]


# ─────────────────────────── Australian page furniture (real pages, 2026-12-23) ───────────────────────────
def _au(page: str, no: int, side: str, division: str) -> str:
    """A page of the Cyber Security Act 2024 as PDFium reads it: heading first, notice last."""
    top = (f"Cyber Incident Review Board Part 5\n{division[1]} {division[0]}\nSection {no}\n"
           f"No. 98, 2024 Cyber Security Act 2024 {no}\n" if side == "right" else
           f"Part 5 Cyber Incident Review Board\n{division[0]} {division[1]}\nSection {no}\n"
           f"{no} Cyber Security Act 2024 No. 98, 2024\n")
    lines = [f"Note {w}: see also the rules." for w in ("one", "two")] if side == "right" else []
    return "\n".join([top + page, *lines, "Authorised Version C2024A00098 registered 05/12/2024"])


def _au_pages(broken: str, after: str) -> list[str]:
    d3, d4 = ("Division 3", "Reviews"), ("Division 4", "Establishment, functions and powers of the Board")
    body = "The Board may cause a review to be\nconducted in relation to an\nincident of number {}."
    out = [_au(body.format("abcdefgh"[i]), 60 + i, "left" if i % 2 else "right", d3) for i in range(5)]
    return out + [_au(broken, 65, "left", d3), _au(after, 66, "right", d4)]


def test_a_heading_printed_on_one_page_only_is_not_a_missing_line():
    # "Division 4 Establishment, functions and powers of the Board" stands on this page and no
    # other; the line under it ("Cyber Security Act 2024 No. 98, 2024") is on every page.
    pages = _au_pages("62 Functions of the Board\n(1) The Board has the function of deciding which "
                      "cyber security incident may be reviewed.",
                      "(2) It is not a function of the Board to apportion blame for the incident.")
    got = original_pdf.locate_pages(
        "(1) The Board has the function of deciding which cyber security incident may be reviewed.\n"
        "(2) It is not a function of the Board to apportion blame for the incident.",
        len(pages), pages.__getitem__)
    assert got["left_out"] == [] and got["status"] in ("exact", "normalised")


def test_the_first_letter_of_the_footer_is_not_taken_for_a_paragraph_mark():
    # "…satisfied that:" / "Authorised Version" / "(a) the relevant": the quote's "a" matched the
    # A of "Authorised", and the real "(a)" was then reported as left out of the quote.
    pages = _au_pages("(3) Before the regulations are made, the Minister must be satisfied that:",
                      "(a) the relevant agency has been consulted about the proposed regulations;")
    got = original_pdf.locate_pages(
        "(3) Before the regulations are made, the Minister must be satisfied that:\n"
        "(a) the relevant agency has been consulted about the proposed regulations;",
        len(pages), pages.__getitem__)
    assert got["left_out"] == [] and got["status"] in ("exact", "normalised")


def test_a_dropped_line_of_law_at_a_page_top_is_still_reported():
    pages = _au_pages("(1) The Board may do any of the following in relation to an incident:",
                      "(a) appoint an expert to assist with the review;\nor\n"
                      "(b) request that a person give information to the Board.")
    got = original_pdf.locate_pages(
        "(1) The Board may do any of the following in relation to an incident:\n"
        "(a) appoint an expert to assist with the review;\n"
        "(b) request that a person give information to the Board.",
        len(pages), pages.__getitem__)
    assert got["left_out"] == ["or"] and got["status"] == "approximate"


# ── the link must mark the quote, not the first place its opening words occur ─────────────────
def _first_match(url: str, page: str) -> str:
    """What a browser marks: the first start after the prefix, to the first end before the suffix."""
    from urllib.parse import unquote
    parts = [unquote(p) for p in url.split(":~:text=")[1].split(",")]
    pre = parts.pop(0)[:-1] if parts[0].endswith("-") else ""
    suf = parts.pop()[1:] if parts[-1].startswith("-") else ""
    a = page.find(parts[0])
    while pre and not page[:a].rstrip().endswith(pre):
        a = page.index(parts[0], a + 1)
    if len(parts) == 1:
        return parts[0]
    z = page.index(parts[1], a + len(parts[0]))
    while suf and not page[z + len(parts[1]):].lstrip().startswith(suf):
        z = page.index(parts[1], z + 1)
    return page[a:z + len(parts[1])]


@pytest.mark.parametrize("page,quote", [
    # start words used earlier in the page (gov.cn, the Data Security Law)
    ("网信部门，依照本法统筹协调。\n第三条 国家保护数据。\n网信部门，会同有关部门制定办法，并依法施行。\n第四条 完。",
     "网信部门，会同有关部门制定办法，并依法施行。"),
    # end words used earlier inside the quote (gov.cn 2023 No. 10566)
    ("第一条 总则。\n第二条 处理者应当备案，由主管部门批准。\n出境的，应当评估，由主管部门批准。\n第三条 附则。",
     "第二条 处理者应当备案，由主管部门批准。\n出境的，应当评估，由主管部门批准。"),
    # the whole line occurs twice: only the words before it tell them apart (pravo.gov.ru)
    ("Статья 1. Закон\nот 08.08.2024 № 303-ФЗ\nСтатья 2. Данные граждан\nот 08.08.2024 № 303-ФЗ\nконец",
     "от 08.08.2024 № 303-ФЗ"),
    ("in the case of a widget the keeper must act at once.\nHeading\n"
     "in the case of a widget the keeper must record the sale and keep the record for five years.",
     "in the case of a widget the keeper must record the sale and keep the record for five years."),
])
def test_the_link_marks_the_quote_itself(page, quote):
    url = original_html.text_fragment_url("https://a.gov/x", quote, page)
    if quote.startswith("от"):
        # located at its first place, so that is the one marked, and nothing longer
        assert _first_match(url, page) == quote
        return
    start = page.index(quote)
    got = _first_match(url, page)
    assert page.index(got) == start and len(got) >= len(quote) - 2


def test_a_heading_the_contents_list_repeats_is_skipped():
    page = ("Contents of chapters\nA. Governance\nChapter II\nContents of chapters\nA. Governance\n"
            "7. The bank shall put in place a framework for its cyber security centre.")
    url = original_html.text_fragment_url(
        "https://a.gov/x", "A. Governance\n7. The bank shall put in place a framework for its cyber "
        "security centre.", page)
    assert _first_match(url, page).startswith("7. The bank")


def test_the_links_words_are_never_the_sites_own():
    from backend.pipeline import page_frame
    law = "第一条 处理个人信息应当遵循合法原则。\n第二条 本办法自2024年1月5日起施行。"
    seen = ("办法_中央网络安全和信息化委员会办公室\n设为首页\n加入收藏\n当前位置：\n首页\n办法\n2024年01月05日 22:52\n"
            "来源：\n中国网信网\n【打印】\n【纠错】\n" + law + "\n关闭\n学习强国\n微信\n返回顶部\n"
            "Produced By CMS 网站群内容管理系统 publishdate:2024/01/05 22:52:13")
    assert page_frame.strip(seen) == law and page_frame.strip(law) == law
    url = original_html.text_fragment_url("https://a.gov/x", seen)
    assert "publishdate" not in url and "%3A" not in url and "52" not in url.split("text=")[1]
    # A clock is not a place to cut, whatever line it stands in.
    assert original_html._ends("发布时间为2024年1月5日 22:52:13 的公告", True).endswith("22:52:13 的公告")


def test_an_entry_page_gets_no_mark_and_says_what_it_shows():
    m = _m("8. The Data Fiduciary shall protect personal data.", _put(b"section text", "txt"),
           source_url="https://indiacode.gov.in/handle/123456789/1")
    url, said = original.official_link(m)
    assert url == m.source_url and "not its text" in said


# ── Thai: marks out of place ────────────────────────────────────────────────────────────────
TH_PAGES = ["หน้า ๑๐\nเล่ม ๑๓๘ ตอนพิเศษ ๒๐๘ ง ราชกิจจานุเบกษา ๖ กันยายน ๒๕๖๔\nข้อ ๔ ให้หน่วยงานของรัฐจัดทําแนวปฏบิัติ",
            "หนา ๑๑ ้\nเลม ๑๓๘ ตอนพิเศษ ๒๐๘ ง ราชกิจจานุเบกษา ๖ กันยายน ๒๕๖๔\n่\nและแจ้งต่อสํานักงานภายในหนึ่งปี"]
TH_QUOTE = "ข้อ ๔ ให้หน่วยงานของรัฐจัดทำแนวปฏิบัติ\nและแจ้งต่อสำนักงานภายในหนึ่งปี"


def test_a_thai_mark_out_of_place_is_still_the_same_words():
    got = original_pdf.locate_pages(TH_QUOTE, 2, TH_PAGES.__getitem__)
    assert got["status"] == "normalised" and got["left_out"] == [] and {p[0] for p in got["pieces"]} == {0, 1}


def test_a_different_thai_mark_is_said_to_differ():
    # ไม่ (not) and ไม้ (wood) have the same letters
    page = ["ข้อ ๕ ผู้ให้บริการไม้ต้องแจ้งต่อสำนักงานคณะกรรมการ"]
    got = original_pdf.locate_pages("ข้อ ๕ ผู้ให้บริการไม่ต้องแจ้งต่อสำนักงานคณะกรรมการ", 1, page.__getitem__)
    assert got["status"] == "approximate" and got["pieces"]



def test_an_editors_note_under_the_page_is_not_a_missing_line():
    pages = ["12. (1) Every reporting entity shall maintain a record of all transactions\n"
             "1. Subs. by Act 2 of 2013, s. 9, for section 12 (w.e.f. 15-2-2013).\n16",
             "and furnish it to the Director within the time that may be prescribed."]
    got = original_pdf.locate_pages("12. (1) Every reporting entity shall maintain a record of all transactions "
                                    "and furnish it to the Director within the time that may be prescribed.",
                                    2, pages.__getitem__)
    assert got["left_out"] == [] and got["status"] == "exact"
    # the same words in the middle of a page are not an editor's note under it
    pages[0] = pages[0].replace("\n16", "\nand keep each record for five years after the transaction ends\n")
    assert original_pdf._law_lines("1. Subs. by Act 2 of 2013, s. 9, for section 12.\n", 0, 2, pages.__getitem__)


def test_note_numbers_that_differ_are_not_other_words():
    page = ["8. Authentication. (a) obtain the consent of an individual, 2[or in the case of a child, of "
            "the parent] before collecting his identity information 3*** for authentication"]
    quote = page[0].replace("2[", "1[").replace("3***", "2***")
    got = original_pdf.locate_pages(quote, 1, page.__getitem__)
    assert got["status"] == "normalised" and got["left_out"] == []


def test_a_line_printed_below_the_quote_is_not_missing_from_it():
    # PDF order: clause 5 up to its last line, then clause 6's heading, then clause 5's last line
    a, b, c = "5.3 Data may be disclosed to these parties;", "6. SECURITY PRINCIPLE", "and by the relevant authorities."
    page = "\n".join((a, b, c))
    top = {a: .1, b: .5, c: .2}

    def rects(_p, s, e):
        ln = next(x for x in (a, b, c) if page.index(x) <= s < page.index(x) + len(x))
        return [[.1, top[ln], .5, .02]]
    ask = lambda: original_pdf.locate_pages(a + "\n" + c, 1, lambda _i: page, None, rects)     # noqa: E731
    assert ask()["left_out"] == [] and ask()["status"] in ("exact", "normalised")
    top[b] = .15                                          # printed between the two: missing
    assert ask()["left_out"] == [b]
