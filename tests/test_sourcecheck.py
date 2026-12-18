"""The "Check the quote" pane: highlight contrast in both themes, where the law's text comes
from, and the persistence that keeps it addressable after a run."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from backend.export import source_text
from frontend import sourcecheck, theme


def _token(block: str, name: str) -> str:
    for part in block.replace("\n", "").split(";"):
        k, _, v = part.partition(":")
        if k.strip() == name:
            return v.strip()
    raise KeyError(name)


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_highlight_meets_wcag_aa_in_both_themes(mode):
    hl = sourcecheck.HIGHLIGHT[mode]
    panel = _token(theme.LIGHT if mode == "light" else theme.DARK, "--panel")
    assert panel == sourcecheck.PANEL[mode]
    # text inside the mark: 4.5:1
    assert sourcecheck.contrast(hl["--hl-bg"], hl["--hl-ink"]) >= 4.5
    # the marked region against the panel around it: 3:1 non-text contrast, via the edge
    assert sourcecheck.contrast(hl["--hl-edge"], panel) >= 3.0


def test_contrast_formula_known_values():
    assert round(sourcecheck.contrast("#000000", "#ffffff"), 1) == 21.0
    assert round(sourcecheck.contrast("#777777", "#ffffff"), 2) == pytest.approx(4.48, abs=0.01)


def _m(snippet, path=None, **kw):
    base = dict(mapping_id="m1", run_id="run-x", economy="CN", indicator_id="P7-I1",
                law_name="某法", article_section="第十五条", source_url="https://example.gov/law",
                verbatim_snippet=snippet, source_pdf_path=path, raw_context_before="",
                raw_context="", raw_context_after="", ocr=SimpleNamespace(used=False),
                law_name_translated=None, snippet_translated=None, translation_target=None)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture()
def dirs(tmp_path, monkeypatch):
    store = tmp_path / "source_texts"
    store.mkdir()
    extracted = tmp_path / "_extracted"
    extracted.mkdir()
    monkeypatch.setattr(source_text, "store_dir", lambda: store)
    monkeypatch.setattr(source_text, "extracted_dir", lambda: extracted)
    return SimpleNamespace(root=tmp_path, store=store, extracted=extracted)


LAW = "\x0c1\x0c\n第十四条\n前文。\n\n\x0c2\x0c\n第十五条\n个人有权撤回其同意。处理者应当提供便捷的撤回同意的方式。\n第十六条\n后文。"


def _fetched(dirs, body: bytes, ext="html"):
    sha = hashlib.sha256(body).hexdigest()
    p = dirs.root / f"{sha[:16]}.{ext}"
    p.write_bytes(body)
    return p, sha[:20]


def test_full_text_from_extraction_cache_with_page_and_heading(dirs):
    path, key = _fetched(dirs, b"<html>raw bytes</html>")
    (dirs.extracted / f"{key}_rapidocr_v5.json").write_text(json.dumps({"text": "old"}), "utf-8")
    (dirs.extracted / f"{key}_rapidocr_v6.json").write_text(json.dumps({"text": LAW}), "utf-8")
    v = sourcecheck.check_view(_m("个人有权撤回其同意。", str(path)))
    assert v["source"].origin == "extraction_cache"
    assert v["match"].status == "exact" and v["tone"] == "found"
    assert v["page"] == 2 and v["has_heading"]
    assert "on page 2, under 第十五条" in v["detail"]
    assert [s["t"] for s in v["segments"] if s["k"] == "m"] == ["个人有权撤回其同意。"]


def test_persist_run_copies_cited_text_and_survives_cache_loss(dirs):
    path, key = _fetched(dirs, b"%PDF-1.7 bytes")
    (dirs.extracted / f"{key}_rapidocr_v6.json").write_text(json.dumps({"text": LAW}), "utf-8")
    m = _m("处理者应当提供便捷的撤回同意的方式。", str(path))
    result = SimpleNamespace(meta=SimpleNamespace(ocr_provider="rapidocr", documents=[]),
                             mappings=[m])
    assert source_text.persist_run(result) == {str(path): key}
    assert source_text.row_key(m) == key
    # the cache is cleared AND the fetched file is gone: the row's file NAME still finds the copy
    for f in dirs.extracted.iterdir():
        f.unlink()
    path.unlink()
    v = sourcecheck.check_view(m)
    assert v["source"].origin == "saved" and v["match"].status == "exact"


def test_past_run_without_full_text_falls_back_to_passage_and_says_so(dirs):
    m = _m("撤回其同意", None, raw_context_before="第十五条\n个人有权", raw_context="撤回其同意。",
           raw_context_after="第十六条")
    v = sourcecheck.check_view(m)
    assert v["source"].origin == "passage"
    assert v["match"].status == "exact"
    assert any("Only a short passage" in n["lead"] for n in v["notes"])


def test_not_found_and_approximate_are_said_in_words(dirs):
    path, key = _fetched(dirs, b"bytes-2")
    (dirs.extracted / f"{key}_paddle_v6.json").write_text(json.dumps({"text": LAW}), "utf-8")
    v = sourcecheck.check_view(_m("任何数据必须存储在境内服务器上并经批准方可出境。", str(path)))
    assert v["match"].status == "not_found" and v["title"] == "Not found in the document"
    assert "not found in the stored document" in v["detail"]
    v = sourcecheck.check_view(_m("个人有权撤销其同意。处理者应当提供便利的撤回同意的方式。", str(path)))
    assert v["match"].status == "approximate" and v["tone"] == "approx"
    assert "does not appear exactly" in v["detail"]
    assert "under" not in v["detail"] and not v["has_heading"]   # no heading claim for a near-miss


def test_scanned_document_is_labelled(dirs):
    m = _m("撤回", None, raw_context="撤回", ocr=SimpleNamespace(used=True))
    v = sourcecheck.check_view(m)
    assert any(n["lead"] == "Scanned document." for n in v["notes"])


def test_translation_is_kept_apart_from_the_quote():
    m = _m("个人有权撤回其同意。", snippet_translated="An individual may withdraw consent.",
           translation_target="English")
    html = sourcecheck.quote_card_html(m)
    q = html.index("<blockquote")
    x = html.index("machine-made, not the citation")
    assert q < x and "An individual" not in html[q:html.index("</blockquote>")]
