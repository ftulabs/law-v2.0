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


NOTICE = (f"ด้วยเหตุดังต่อไปนี้ {RULE * 4}\n1. เหตุผลในการออกประกาศ\n{RULE}\n2. ขอบเขตการบังคับใช้\n{RULE}\n"
          f"3. เนื้อหา\n3.1 คำจำกัดความ\n{RULE}\n3.2 หลักเกณฑ์\n{RULE}\n3.2.1 การเก็บบันทึก\n{RULE}\n"
          f"1 เรือกลไฟ\n2 เรือลากจูง\n3 เรือนำร่อง\n4 เรือขุด\n90 วันนับแต่วันที่ได้รับแจ้ง\n3.2.2 การรายงาน\n{RULE}\n"
          f"๔. วันเริ่มต้นบังคับใช้\n{RULE}\n")


def test_a_dotted_outline_is_cut_at_its_numbers():
    labels, kept, _ = _split(NOTICE)
    assert labels == ["Opening text", "ข้อ 1", "ข้อ 2", "ข้อ 3", "ข้อ 3.1", "ข้อ 3.2", "ข้อ 3.2.1", "ข้อ 3.2.2", "ข้อ ๔"]
    assert "4 เรือขุด" in kept and "90 วัน" in kept               # the list stays in 3.2.1


def test_an_attachment_that_counts_from_1_again_is_labelled_as_one():
    annex = f"1. กรอบ\n{RULE}\n1.1 หลัก\n{RULE}\n1.2 รอง\n{RULE}\n2. ขั้นตอน\n{RULE}\n"
    labels, _, _ = _split(NOTICE + annex)
    assert labels[-4:] == ["ภาคผนวก, ข้อ 1", "ภาคผนวก, ข้อ 1.1", "ภาคผนวก, ข้อ 1.2", "ภาคผนวก, ข้อ 2"]


def test_a_list_of_names_is_left_whole():
    text = "ให้แต่งตั้งบุคคลดังต่อไปนี้\n" + "".join(f"{n}. นายสมชาย ใจดี\n" for n in range(1, 20))
    assert _split(text)[0] == ["(document)"]


CLAUSES = "".join(f"ข้อ {n} {RULE * 2}\n" for n in "๑๒๓๔")
CLOSING = "ประกาศ ณ วันที่ ๔ สิงหาคม พ.ศ. ๒๕๖๕\nสมชาย ใจดี\nผู้อำนวยการท่าเรือ\n\n\x0c3\x0c\n"


def test_what_follows_the_signature_is_an_attachment():
    labels, kept, _ = _split(CLAUSES + CLOSING + "แบบคำขอจดทะเบียนเรือ\n" + (RULE + "\n") * 12)
    assert labels == ["ข้อ ๑", "ข้อ ๒", "ข้อ ๓", "ข้อ ๔", "ภาคผนวก"]


def test_an_attachment_with_headings_and_an_outline_is_cut_at_them():
    text = (CLAUSES + CLOSING + f"ภาคผนวก ก\n{RULE * 6}\nภาคผนวก ข\n"
            + "".join(f"{n} หัวข้อ\n{RULE}\n" for n in ("๑.", "๑.๑", "๑.๒", "๒.", "๒.๑")))
    assert _split(text)[0][4:] == ["ภาคผนวก ก", "ภาคผนวก ข", "ภาคผนวก ข, ข้อ ๑",
                                   "ภาคผนวก ข, ข้อ ๑.๑", "ภาคผนวก ข, ข้อ ๑.๒", "ภาคผนวก ข, ข้อ ๒", "ภาคผนวก ข, ข้อ ๒.๑"]


def test_a_signature_with_nothing_after_it_stays_in_the_last_clause():
    assert _split(CLAUSES + CLOSING)[0] == ["ข้อ ๑", "ข้อ ๒", "ข้อ ๓", "ข้อ ๔"]
