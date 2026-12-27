"""Indonesian article splitting on BPK gazette text (defects measured 2026-09-26)."""
from backend.pipeline.extraction import extract_provisions
from backend.schemas import DiscoveredDoc, DocFormat, Economy, OCRMetrics

FILL = "Penyelenggara Sistem Elektronik wajib melaksanakan ketentuan ini dengan baik.\n"


def _split(text):
    doc = DiscoveredDoc(doc_id="ID-t", economy=Economy.ID, title="Peraturan Menteri",
                        source_url="https://peraturan.bpk.go.id/Download/1/x.pdf", portal="x",
                        fmt=DocFormat.PDF_TEXT)
    return extract_provisions(doc, text, OCRMetrics(used=False, provider="none", pages=3,
                                                    chars=len(text)))


def _body(n):
    return "".join(f"Pasal {i}\n{FILL * 2}" for i in range(1, n + 1))


def test_a_wrapped_cross_reference_is_not_a_new_article():
    text = (_body(16) + "Pasal 17\n(1) Pusat data Penyelenggara Sistem Elektronik untuk pelayanan "
            "publik sebagaimana dimaksud dalam\nPasal 3 wajib ditempatkan dalam wilayah negara "
            "Republik Indonesia.\n" + FILL + "Pasal 18\n" + FILL * 2)
    ps = {p.article_section: p.verbatim_snippet for p in _split(text)}
    assert "wajib ditempatkan dalam wilayah" in ps["Pasal 17"]
    assert list(ps).count("Pasal 3") == 1


def test_the_page_catchword_gives_way_to_the_real_heading():
    text = (_body(20) + "...\nPasal 21\n\n\x0c18\x0c\nREPUBLIK INDONESIA\n-18-\nPasal 21\n(1) "
            + FILL * 2 + "Pasal 22\n" + FILL * 2)
    labels = [p.article_section for p in _split(text)]
    assert labels.count("Pasal 21") == 1


def test_the_elucidation_is_cut_off():
    body = _body(40) + "Pasal 41\nPeraturan Pemerintah ini mulai berlaku pada tanggal diundangkan.\n"
    elu = ("\nP E N J E L A S A N\nATAS\nPERATURAN PEMERINTAH\nI. UMUM\n"
           "wajib menempatkan pusat data di wilayah Indonesia.\nII. PASAL DEMI PASAL\n"
           + "".join(f"Pasal {i}\nCukup jelas.\n" for i in range(1, 42)))
    ps = _split(body + elu)
    assert [p.article_section for p in ps].count("Pasal 1") == 1
    assert "pusat data" not in ps[-1].verbatim_snippet


def test_misread_digits_are_repaired_in_the_label_only():
    text = _body(69) + "Pasal 7O\nSetiap Orang dilarang menjual Data Pribadi milik orang lain.\n" + FILL
    last = _split(text)[-1]
    assert last.article_section == "Pasal 70"


def test_an_indonesian_localisation_rule_is_on_topic_for_pillar_6():
    # PP 71/2019 art. 20(2), quarantined as "no pillar concept terms" on 2026-09-26
    from backend.pipeline.confidence import topical_grounded
    s = ("(2) Penyelenggara Sistem Elektronik Lingkup Publik wajib melakukan pengelolaan, "
         "pemrosesan, dan/atau penyimpanan Sistem Elektronik dan Data Elektronik di wilayah "
         "Indonesia.")
    assert topical_grounded(s, 6)


def test_an_annex_is_split_into_its_own_entries_not_left_in_the_last_article():
    body = _body(7) + "Pasal 8\nPeraturan Menteri ini mulai berlaku pada tanggal diundangkan.\n"
    annex = ("LAMPIRAN I\nPERATURAN MENTERI KOMUNIKASI DAN DIGITAL\nNOMOR 15 TAHUN 2025\n"
             "A. SEKTOR POS, TELEKOMUNIKASI, DAN PENYIARAN\n"
             "1. STANDAR KEGIATAN USAHA AKTIVITAS KURIR\n" + FILL * 3 +
             "2. STANDAR KEGIATAN USAHA JASA TELEPONI\n1. Ruang Lingkup layanan telepon.\n"
             "Penyelenggara wajib merekam dan menyimpan data penggunaan pelanggan paling "
             "singkat 3 (tiga) bulan.\n" + FILL * 2)
    ps = {p.article_section: p.verbatim_snippet for p in _split(body + annex)}
    assert "Lampiran I, A.2" in ps and "paling singkat 3" in ps["Lampiran I, A.2"]
    assert "LAMPIRAN" not in ps["Pasal 8"]
    assert "Lampiran I, A.1" in ps          # the mixed-case "1. Ruang Lingkup" stays inside A.2


# ── 2026-12-25: headings a poor text layer fuses or misreads (196 articles in 13 instruments) ──

def test_fused_and_misread_headings_are_read_where_the_number_is_missing():
    text = (_body(1) + "Pasa12\n" + FILL * 2 + "Pasa1 3\n" + FILL * 2 + "Pasal 4\n" + FILL * 2
            + "Pasal5\n" + FILL * 2
            + "".join(f"Pasal {i}\n{FILL * 2}" for i in range(6, 10))
            + "Pasal lO\n" + FILL * 2 + "Pasal 1 1\n" + FILL * 2)
    assert [p.article_section for p in _split(text)] == [f"Pasal {i}" for i in range(1, 12)]


def test_a_digit_read_as_a_letter_fills_its_own_gap_only():
    text = (_body(71) + "PasalT2\n" + FILL * 2 + "Pasal 73\n" + FILL * 2
            + "Ketentuan ini berlaku pula bagi\nPasal2T\n" + FILL + "Pasal 74\n" + FILL * 2)
    assert [p.article_section for p in _split(text)] == [f"Pasal {i}" for i in range(1, 75)]


def test_a_number_on_the_line_beside_its_heading():
    text = ("Pasal\n1\nDalam Peraturan Pemerintah ini yang dimaksud dengan sistem elektronik.\n" + FILL
            + "Pasal 2\n" + FILL * 2 + "Pasal 3\n" + FILL * 2 + "4\nPasal\n(1)\n" + FILL * 2)
    assert [p.article_section for p in _split(text)] == [f"Pasal {i}" for i in range(1, 5)]


def test_an_amending_instruments_roman_article_is_not_article_1():
    text = ("Pasal I\nBeberapa ketentuan dalam Peraturan Menteri diubah sebagai berikut:\n"
            "Pasal 5\n" + FILL * 2 + "Pasal 9A\n" + FILL * 2 + "Pasal 12\n" + FILL * 2)
    assert "Pasal 1" not in [p.article_section for p in _split(text)]


def test_a_cited_article_alone_on_its_line_is_not_a_heading():
    text = (_body(96) + "Pasal 97\nPelindungan dilakukan terhadap Sistem Elektronik yang dikelolanya "
            "sebagaimana dimaksud dalam\nPasal 64\n.\n" + FILL + "Pasal 98\n" + FILL * 2)
    ps = _split(text)
    assert [p.article_section for p in ps] == [f"Pasal {i}" for i in range(1, 99)]
    assert "Pasal 64" in ps[96].verbatim_snippet and FILL.strip() in ps[96].verbatim_snippet


def test_a_catchword_followed_by_dots_still_opens_its_article():
    # PP 71/2019 art. 75: the real heading is misread, the page's catchword is what is left
    text = _body(16) + "Pasal 17\n. .\n" + FILL * 2 + "Pasal 18\n" + FILL * 2
    assert [p.article_section for p in _split(text)][-2:] == ["Pasal 17", "Pasal 18"]


ANNEX_TEXT = "Penyelenggara wajib menyimpan catatan setiap kapal yang masuk dan keluar pelabuhan. " * 14


def _with_annex(annex: str):
    body = "".join(f"Pasal {n}\n(1) {ANNEX_TEXT[:300]}\n" for n in range(1, 6))
    doc = DiscoveredDoc(doc_id="d", title="Peraturan Pelabuhan", economy=Economy.ID, portal="Example",
                        source_url="https://e.example/d", fmt=DocFormat.PDF_TEXT, law_name="Peraturan Pelabuhan")
    return [p.article_section for p in extract_provisions(doc, body + annex, OCRMetrics())]


def test_a_long_annex_is_cut_at_its_chapters():
    annex = ("LAMPIRAN I\nPERATURAN MENTERI PELABUHAN\nNOMOR 5 TAHUN 2021\n"
             + "".join(f"BAB {n}\nJUDUL\n{ANNEX_TEXT * 2}\n" for n in ("I", "II", "III")))
    assert _with_annex(annex)[5:] == ["Lampiran I", "Lampiran I, BAB I", "Lampiran I, BAB II",
                                      "Lampiran I, BAB III"]


def test_an_annex_heading_fused_with_its_title_block_closes_the_last_article():
    annex = ("LAMPIRANI PERATURANMENTERIPELABUHAN\nNOMOR 5 TAHUN 2021\n" + "Standar ini berlaku.\n"
             + "Pasal 1\nPara pihak sepakat menyimpan catatan kapal selama lima tahun.\n")
    assert _with_annex(annex)[5:] == ["Lampiran I"]


def test_the_skeleton_of_a_report_form_does_not_cut_its_annex():
    annex = ("LAMPIRAN\nPERATURAN MENTERI PELABUHAN\nNOMOR 5 TAHUN 2021\n" + ANNEX_TEXT * 4
             + "\nBAB I PENDAHULUAN\nBAB II LAPORAN\nBAB III PENUTUP\n")
    assert _with_annex(annex)[5:] == ["Lampiran"]


def test_a_heading_that_lost_its_number_is_named_by_its_neighbours():
    from backend.pipeline.extraction import _headings_id

    def labels(*heads):
        return [b[2] for b in _headings_id("\n".join(f"{h}\nKetentuan yang wajib dipenuhi." for h in heads))]
    assert labels("Pasal 45", "Pasal :", "Pasal 47") == ["Pasal 45", "Pasal 46", "Pasal 47"]
    assert labels("Pasal 45", "Pasal :", "Pasal 48") == ["Pasal 45", "Pasal 48"]      # which one?
    assert labels("Pasal 45", "Pasd 46", "Pasa] 47", "pasal 48") == [f"Pasal {n}" for n in range(45, 49)]
