"""Thai PDFs: the text layer put back into the letters the page shows. Lines from the Royal Gazette."""
from __future__ import annotations

from backend.pipeline import ocr, thai_text
from frontend import quote_locator as ql


def _chars(items):
    return [dict(text=t, x0=a, x1=b, top=10, width=b - a, height=12) for t, a, b in items]


def test_the_vowel_am_gets_its_ring_back():
    assert thai_text.repair("ตามที่ก าหนด และต่ า") == "ตามที่กำหนด และต่ำ"
    assert thai_text.repair("มาตรา ๑ การ ให้ความ") == "มาตรา ๑ การ ให้ความ"
    assert thai_text.repair("a\uf70a\uf710\uf711") == "a\u0e48\u0e31\u0e4d"


def test_a_mark_stays_on_the_letter_the_file_puts_it_on():
    # "ดังต่อ": the mark is drawn over the edge of the next letter
    chars = _chars([("ด", 0, 6), ("ั", 6.4, 6.4), ("ง", 6, 11), ("ต", 11, 17)])
    thai_text.anchor_marks(chars)
    assert "".join(c["text"] for c in sorted(chars, key=lambda c: c["x0"])) == "ดังต"


def test_the_space_that_stands_for_the_ring_is_not_left_after_the_vowel():
    chars = _chars([("อ", 0, 6), (" ", 6.5, 6.5), ("า", 6.3, 11), ("น", 11, 17)])
    thai_text.anchor_marks(chars)
    assert "".join(c["text"] for c in sorted(chars, key=lambda c: c["x0"])) == "อำน"


def test_the_gazettes_page_heading_is_dropped_even_when_printed_once():
    law = "ข้อ ๕ กรณีที่หน่วยงานของรัฐประสบเหตุภัยคุกคามทางไซเบอร์ ให้รายงานต่อสำนักงาน"
    head = "หน้า ๔๐\nเล่ม ๑๔๐ ตอนพิเศษ ๑๐๗ ง ราชกิจจานุเบกษา ๙ พฤษภาคม ๒๕๖๖\n"
    assert thai_text.strip_gazette_heading(head + law) == law
    assert ocr._strip_running_chrome([head + law, law]) == [law, law]
    # the gazette named in a sentence, and a line "page 5" of a form, are not the heading
    said = "ให้ใช้บังคับตั้งแต่วันถัดจากวันประกาศในราชกิจจานุเบกษาเป็นต้นไป\nหน้า ๕"
    assert thai_text.strip_gazette_heading(said) == said


def test_only_thai_documents_are_read_again():
    v = ocr.EXTRACT_FORMAT_VERSION
    assert ocr._extract_cache_path("k", "mock", "TH").name != ocr._extract_cache_path("k", "mock", "MY").name
    assert ocr._extract_cache_path("k", "mock", "MY").name == f"k_mock_{v}.json"


def test_native_digits_and_a_lost_ring_are_the_same_words():
    m = ql.locate("มาตรา 28 ตามที่กำหนด", "ก่อน มาตรา ๒๘ ตามที่ก าหนด หลัง")
    assert m.status == "normalised" and m.score == 1.0
