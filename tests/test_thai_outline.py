"""Thai notices with no ข้อ: an outline is cut at its own numbers, and nothing is dropped
(2026-12-25). All texts are invented."""
from __future__ import annotations

from backend.pipeline import extraction
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

RULE = "ให้ผู้ประกอบธุรกิจจัดทำบันทึกรายการเรือเข้าออกและเก็บรักษาไว้ตามระยะเวลาที่กำหนดในประกาศฉบับนี้ "


def _split(text):
    doc = DiscoveredDoc(doc_id="d", title="ประกาศท่าเรือ", economy=Economy.TH, portal="Example",
                        source_url="https://e.example/d", fmt=DocFormat.PDF_TEXT, law_name="ประกาศท่าเรือ")
    ps = extraction.extract_provisions(doc, text, OCRMetrics())
    return [p.article_section for p in ps], "".join(p.verbatim_snippet for p in ps), doc.split_state


def test_an_english_line_in_an_unnumbered_thai_text_does_not_cut_it():
    text = (RULE + "\n") * 150 + "Section 9 of the Harbour Act\nPart 2 Pilots\nRule 4 Tugs\n" + (RULE + "\n") * 150
    labels, kept, state = _split(text)
    assert state == "passages" and len(kept) > 0.98 * len(text.strip())
    assert not any(label.startswith(("Section", "Part", "Rule")) for label in labels)
