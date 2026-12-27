"""peraturan.bpk.go.id: a law in several files, and what amended or replaced it. Synthetic pages in
the shape the site serves (2026-12-27); no network."""
from backend.pipeline import bpk_relations as R, fetch, portal, volumes
from backend.schemas import Economy

BASE = "https://peraturan.bpk.go.id"


def _url(n):
    return f"{BASE}/Details/{n}/uu-{n}"


def _page(title="Undang-undang (UU) Nomor 1 Tahun 2001 tentang Contoh", files=(), **relations):
    links = "".join(f'<a href="/Download/{i}/{f}">x</a>' for i, f in enumerate(files, 1))
    blocks = "".join(
        f'<div class="row mb-4"> <div class="col-12"> {name.replace("_", " ")} : </div> </div>'
        '<div class="row"><ol type="a">' + "".join(
            f'<li class="mb-4"> <a class="text-danger" href="/Details/{n}/uu-{n}">UU No. {n}</a> '
            f'<span class="text-muted">tentang</span> Hal {n} <br /></li>' for n in ids)
        + "</ol></div>" for name, ids in relations.items())
    return (f'<html><div class="col-3">Judul</div> <div class="col-9"> {title} </div>'
            f"{links}{blocks}</html>")


def _doc(n, score):
    return portal.make_doc(Economy.ID, _url(n), f"UU Nomor {n} — Hal {n}", "p", score=score)


def _follow(docs, pages, room=5):
    said = []
    R.follow(docs, {"max_added": room}, Economy.ID, "p",
             lambda u: pages.get(int(R._key(u))), said.append)
    return {int(R._key(d.source_url)): d.relevance_score for d in docs}, said


def test_only_files_marked_as_parts_of_the_text_are_joined():
    split = _page(files=["UU_7_-_Batang_Tubuh_-_Hal._1-150.pdf", "UU_7_-_Batang_Tubuh_-_Hal._151-317.pdf",
                         "UU_7_-_Penjelasan.pdf", "UU_7_-_Lampiran_I.pdf"])
    assert [u.rsplit("_", 1)[1] for u in R.body_files(split, BASE)] == ["1-150.pdf", "151-317.pdf"]
    copies = _page(files=["UU%201.pdf", "UU%201%20-%20Terjemahan.pdf", "UU%201_Penjelasan.pdf"])
    assert len(R.body_files(copies, BASE)) == 1


def test_a_law_in_two_files_is_fetched_whole(monkeypatch):
    page = _page(files=["Batang_Tubuh_-_Hal._1-9.pdf", "Batang_Tubuh_-_Hal._10-19.pdf"])
    monkeypatch.setattr(fetch, "landing_page", lambda u, log=print: page)
    assert len(volumes.body_urls(Economy.ID, _url(7))) == 2


def test_the_amending_instrument_is_read_beside_what_it_amends():
    pages = {1: _page(Diubah_dengan=[2, 3]), 2: _page("Undang-undang (UU) Nomor 2 Tahun 2002 tentang "
             "Perubahan atas Contoh"), 3: _page(Dicabut_dengan=[9])}
    docs = [_doc(1, 0.8)]
    scores, _ = _follow(docs, pages)
    assert scores == {1: 0.8, 2: 0.79}                    # 3 was repealed itself
    assert docs[1].title == "Undang-undang (UU) Nomor 2 Tahun 2002 — Perubahan atas Contoh"


def test_a_repealed_law_brings_its_successor_and_not_its_amendments():
    pages = {1: _page(Dicabut_dengan=[5], Diubah_dengan=[2]), 5: _page(Diubah_dengan=[6]), 6: _page()}
    assert _follow([_doc(1, 0.8)], pages)[0] == {1: 0.8, 5: 0.79}      # 6 does not name 5


def test_every_row_says_when_its_text_is_not_the_one_in_force():
    docs = [_doc(1, 0.8), _doc(2, 0.7), _doc(3, 0.6)]
    _follow(docs, {1: _page(Dicabut_dengan=[5]), 2: _page(Diubah_dengan=[6]), 3: _page(), 5: _page(), 6: _page()})
    assert docs[0].validity_note.startswith("NOT IN FORCE: replaced by UU No. 5 ")
    assert docs[1].validity_note.startswith("AS FIRST MADE: later amended by UU No. 6;")
    assert docs[2].validity_note is None
    from backend.pipeline import extraction, mapping
    from backend.schemas import OCRMetrics
    prov = extraction._mk(docs[0], "Pasal 1", "Isi.", (0, 4), "p. 1", OCRMetrics(), 0, "UU 1")
    assert "NOT IN FORCE" in mapping._build_notes(prov, None)


def test_an_amendment_must_name_the_law_it_is_listed_under():
    law = portal.make_doc(Economy.ID, _url(1), "Undang-undang (UU) Nomor 4 Tahun 2023 — Keuangan", "p")
    own = "UU Nomor 4 Tahun 2026 — Perubahan atas Undang-Undang Nomor 4 Tahun 2023 tentang Keuangan"
    other = "UU Nomor 66 Tahun 2024 — Perubahan Ketiga atas Undang-Undang Nomor 17 Tahun 2008 tentang Pelayaran"
    omnibus = "UU Nomor 6 Tahun 2023 — Penetapan Perpu Nomor 2 Tahun 2022 tentang Cipta Kerja"
    assert R._concerns(own, law, True) and not R._concerns(other, law, False)
    assert R._concerns(omnibus, law, False) and not R._concerns(omnibus, law, True)


def test_what_is_read_already_is_not_added_and_the_room_is_kept():
    pages = {1: _page(Diubah_dengan=[2, 3, 4]), 2: _page(), 3: _page(), 4: _page()}
    scores, said = _follow([_doc(1, 0.8), _doc(2, 0.05)], pages, room=1)
    assert scores == {1: 0.8, 2: 0.05, 3: 0.79}
    assert "1 instruments added, 1 left out" in said[-1]


def test_off_without_a_setting():
    docs = [_doc(1, 0.8)]
    R.follow(docs, {}, Economy.ID, "p", lambda u: 1 / 0, print)
    assert len(docs) == 1
