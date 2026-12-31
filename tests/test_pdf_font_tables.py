"""A PDF whose table "code -> letter" is wrong, and single pages whose letters are symbols."""
from backend.pipeline import extraction, ocr, pdf_fonts
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

ASCII = {c: chr(c) for c in range(0x30, 0x7B) if chr(c).isalnum()}


def test_a_digit_sent_to_a_hidden_character_and_a_lost_capital_are_put_back():
    table = {**ASCII, 0x31: "\x18", 0x32: "\x18", ord("T"): "t"}
    assert pdf_fonts.wrong_codes(table) == {0x31: "1", 0x32: "2", ord("T"): "T"}


def test_a_right_table_and_a_font_with_its_own_numbering_are_left_alone():
    assert pdf_fonts.wrong_codes(ASCII) == {}
    shifted = {c: chr(c + 3) for c in range(0x41, 0x55)}
    shifted[0x55] = "\x18"
    assert pdf_fonts.wrong_codes(shifted) == {}
    # a letter that differs in more than its case is not ours to judge
    assert pdf_fonts.wrong_codes({**ASCII, ord("f"): "ﬁ"}) == {}


def _pdf(path, to_unicode):
    """The smallest PDF with one WinAnsi font and the given ToUnicode entries."""
    cmap = ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def "
            "1 begincodespacerange <00> <FF> endcodespacerange "
            f"{len(to_unicode)} beginbfchar\n"
            + "\n".join(f"<{c:02X}> <{ord(u):04X}>" for c, u in to_unicode.items())
            + "\nendbfchar endcmap end end")
    page = "BT /F1 12 Tf 72 700 Td (16. \\(1\\) The Commission shall act.) Tj ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(page)} >>\nstream\n{page}\nendstream",
            "<< /Type /Font /Subtype /TrueType /BaseFont /Times-Roman "
            "/Encoding /WinAnsiEncoding /ToUnicode 6 0 R >>",
            f"<< /Length {len(cmap)} >>\nstream\n{cmap}\nendstream"]
    out, at = b"%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += (f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
            + "".join(f"{a:010d} 00000 n \n" for a in at)
            + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF").encode()
    path.write_bytes(out)
    return str(path)


def test_the_page_is_read_as_printed(tmp_path):
    table = {c: ch for c, ch in ASCII.items()} | {0x20: " ", 0x28: "(", 0x29: ")", 0x2E: "."}
    p = _pdf(tmp_path / "a.pdf", {**table, 0x31: "\x18", ord("T"): "t", ord("C"): "c"})
    assert "16. (1) The Commission shall act." in ocr._pdf_page_texts(p)[1]


def test_schedule_as_the_heading_of_a_section():
    text = ("Membership\n6. The Commission shall consist of a Chairman.\nSchedule\n"
            "7. (1) The provisions of the Schedule shall apply.\nDeclaration\n8. (1) No person.\n")
    found = [m.group(1) for m in extraction._NUMBERED_RE.finditer(text)]
    assert [f.split(".")[0] for f in found] == ["6", "7", "8"]
    assert extraction._NUMBERED_RE.search("Schedule 3\nFees").group(1) == "Schedule 3"


GOOD = "มาตรา ๑ พระราชบัญญัตินี้เรียกว่า พระราชบัญญัติการรักษาความมั่นคงปลอดภัยไซเบอร์ " * 6
BAD = "1>\x0f@0ค\x15>\x0f11/\x0f@1\x0f@11?\x0f1@ค/@//?P\x1bค\x0f ลอ\x16.?0R\x13N อ1์Oห\x0fN " * 8


def test_only_the_damaged_pages_of_a_thai_file_are_read_by_ocr(monkeypatch):
    from backend.pipeline import pdf_inspect
    pages = {1: GOOD, 2: BAD, 3: GOOD}
    monkeypatch.setattr(ocr, "_pdf_page_texts",
                        lambda path, want=None: {p: t for p, t in pages.items() if not want or p in want})
    monkeypatch.setattr(pdf_inspect, "profile_pdf", lambda path, page_texts_fn=None:
                        pdf_inspect.PdfProfile(page_count=3, doc_type="text_based"))
    asked = []
    monkeypatch.setattr(ocr, "_run_provider", lambda provider, path, pages=None, by_page=None: (
        asked.append(pages), by_page.update({p: "ข้อ ๑ ประกาศนี้" for p in pages}),
        ("ข้อ ๑ ประกาศนี้", OCRMetrics(used=True, provider="reader")))[-1])
    text, metrics = ocr._extract_pdf("x.pdf", None, OCRMetrics(), "TH")
    assert asked == [[2]] and "\x0f" not in text and "ข้อ ๑ ประกาศนี้" in text
    assert "1 page(s) re-read" in metrics.notes


def test_a_text_stored_with_hidden_characters_is_read_again_once(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr.settings, "extraction_cache_enabled", True)
    monkeypatch.setattr(ocr, "_content_key", lambda doc: "k")
    monkeypatch.setattr(ocr, "_extract_cache_path", lambda *a: tmp_path / "k.json")
    reads = []
    monkeypatch.setattr(ocr, "_extract_document_text", lambda doc, provider=None: (
        reads.append(1), ("16. (\x18) still damaged", OCRMetrics()))[-1])
    (tmp_path / "k.json").write_text(
        '{"text": "16. (\\u0018) the", "metrics": %s}' % OCRMetrics().model_dump_json(), encoding="utf-8")
    doc = DiscoveredDoc(doc_id="x", economy=Economy.MY, title="t", source_url="https://e.my/x.pdf",
                        portal="p", fmt=DocFormat.PDF_TEXT, local_path="x.pdf")
    ocr.get_document_text(doc)
    ocr.get_document_text(doc)
    assert len(reads) == 1
