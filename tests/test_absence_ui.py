"""An absence row cites a real provision but says the measure is NOT there: no screen may
show it as found."""
import ast
from pathlib import Path
from types import SimpleNamespace

from frontend import findings, matrix

FRONT = Path(__file__).resolve().parents[1] / "frontend"


def _m(article="s 26", conf=0.8, law="Act A", ind="P6-I1", finding=None, notes="", no_ev=False):
    return SimpleNamespace(law_name=law, indicator_id=ind, article_section=article,
                           confidence_score=conf, law_number="", source_url="https://x.test/a",
                           finding=finding, notes=notes, no_ev=no_ev)


def _no_ev(m):
    return m.no_ev


def _rows(ms):
    return matrix.build_rows(ms, _no_ev, lambda u: "x.test")


def test_is_absence_reads_the_field_and_falls_back_to_notes():
    assert findings.is_absence(_m(finding="absence"))
    assert findings.is_absence(_m(notes="ABSENCE FINDING: demo"))
    assert not findings.is_absence(_m(finding="measure", notes="OCR"))
    assert not findings.is_absence(SimpleNamespace())


def test_counts_leave_absences_out_and_keep_placeholders_apart():
    ms = [_m(), _m(finding="absence"), _m(finding="absence", no_ev=True)]
    measures, cited, nothing = findings.split(ms, _no_ev)
    assert (len(measures), len(cited), len(nothing)) == (1, 1, 1)


def test_an_absence_cell_has_its_own_state_and_no_confidence_band():
    cell = _rows([_m(finding="absence", conf=0.99)])[0]["cells"]["P6-I1"]
    assert cell["s"] == "x" and "confidence" not in cell["band"]
    assert not matrix.is_measure_cell(cell)


def test_a_measure_comes_first_in_a_cell_even_when_weaker():
    ms = [_m("s 9", 0.84, finding="absence"), _m("s 1", 0.61)]
    cell = _rows(ms)[0]["cells"]["P6-I1"]
    assert cell["t"] == "s 1" and cell["s"] == "a" and cell["k"] == 1
    assert matrix.cell_mappings(ms, "Act A|P6-I1", _no_ev)[0].article_section == "s 1"


def test_column_totals_and_law_order_count_measures_only():
    ms = [_m(law="Zed", ind="P6-I4"), _m(law="Abs", ind="P6-I1", finding="absence"),
          _m(law="Abs", ind="P6-I2", finding="absence")]
    rows = _rows(ms)
    assert [r["law"] for r in rows] == ["Zed", "Abs"]
    assert matrix.column_state(rows, "P6-I1") == (0, 1)     # not a gap: stated absent
    assert matrix.column_state(rows, "P6-I4") == (1, 0)
    assert matrix.column_state(rows, "P6-I3") == (0, 0)     # a gap


def test_the_component_draws_the_state_and_the_column_wording():
    html = (matrix._DIR / "index.html").read_text(encoding="utf-8")
    assert ".chip.x{" in html and "<small>absent</small>" in html
    assert "not imposed — see citation" in html
    rule = html.split(".chip.x{", 1)[1].split("}", 1)[0]
    assert not any(t in rule for t in ("--good", "--warn", "--bad"))


def test_the_panel_and_legend_say_what_the_row_means():
    src = (FRONT / "evidence.py").read_text(encoding="utf-8")
    assert findings.ABSENCE_HEADING == "Cited to show this measure is NOT imposed"
    fn = next(n for n in ast.parse(src).body
              if isinstance(n, ast.FunctionDef) and n.name == "evidence_panel_html")
    body = ast.get_source_segment(src, fn)
    branch = body.split("if is_cited_absence(m):", 1)[1].split("cb = m.confidence", 1)[0]
    order = [branch.index(k) for k in ("ABSENCE_HEADING", "legal_test_html", "<blockquote",
                                       "m.notes")]
    assert order == sorted(order) and "vcolor" not in branch
    assert "Dashed, “absent”" in (FRONT / "results.py").read_text(encoding="utf-8")


# ── the score tiles follow the measures ──────────────────────────────────────────────
def _scored(ind, score, finding="measure", n=0):
    from backend.schemas import DiscoveryTag, EvidenceMapping, ReviewStatus
    return EvidenceMapping(
        mapping_id=f"{ind}-{finding}-{n}", run_id="r", economy="ID", pillar=6, indicator_id=ind,
        provision_id=f"p{n}", law_name="UU 27/2022", article_section="Pasal 56",
        verbatim_snippet="Dalam melakukan transfer", source_url="https://peraturan.bpk.go.id/x",
        mapping_rationale="r", confidence_score=0.9, discovery_tag=DiscoveryTag.NEW,
        review_status=ReviewStatus.AUTO_ACCEPTED, raw_score=score, finding=finding)


def test_unscored_measures_beside_a_scored_absence_never_read_not_imposed():
    from frontend import evidence
    ms = [_scored("P6-I4", 0.0, "absence"), _scored("P6-I4", None, n=1), _scored("P6-I4", None, n=2)]
    tile = evidence.score_tiles(ms)[0]
    assert (tile["state"], tile["n"], tile["score"]) == ("unscored", 2, None)
    html = evidence.scorecard_html(ms)
    assert "2 measures, not scored yet" in html and "not imposed" not in html


def test_an_absence_alone_reads_not_imposed_and_a_scored_measure_reads_its_score():
    from frontend import evidence
    assert "not imposed" in evidence.scorecard_html([_scored("P6-I1", 0.0, "absence")])
    ms = [_scored("P6-I4", 1.0), _scored("P6-I4", 0.0, "absence", n=1)]
    tile = evidence.score_tiles(ms)[0]
    assert (tile["state"], tile["score"], tile["n"]) == ("scored", 1.0, 1)
