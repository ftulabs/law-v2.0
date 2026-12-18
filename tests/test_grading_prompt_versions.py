"""The grading prompt's versions and its Chinese worked example.

Example 0 of the grading prompt used to be PIPL art.40 → 6.2 — a gold answer, so the prompt
carried one of the answers it is scored on. It was replaced (prompt v2) by a non-gold Chinese
provision with the same teaching value; v1 stays reachable for ablation through
GRADER_PROMPT_VERSION. These tests pin the construction, not the grader's behaviour (that is
measured by `tools/indicator_confusion.py` on the development grader).
"""
import pytest

from backend.pipeline import mapping
from backend.rdtii import get_indicator, get_indicators
from backend.schemas import Economy, OCRMetrics, Provision

PIPL_ART40 = "关键信息基础设施运营者和处理个人信息达到国家网信部门规定数量的个人信息处理者"
NEW_EXAMPLE = "重要数据应当依法在境内存储"


def _prov(snippet="个人信息应当存储在境内。", economy=Economy.CN):
    return Provision(provision_id="p1", doc_id="d", economy=economy, law_name="某办法",
                     article_section="第十条", verbatim_snippet=snippet, source_url="u",
                     ocr=OCRMetrics())


def test_default_prompt_is_v2_and_the_exported_constant_matches_it(monkeypatch):
    monkeypatch.delenv("GRADER_PROMPT_VERSION", raising=False)
    assert mapping.DEFAULT_GRADER_PROMPT_VERSION == "v2"
    assert mapping.grader_prompt_version() == "v2"
    assert mapping.SYSTEM == mapping.grading_system("v2") == mapping.grading_system()


def test_default_prompt_no_longer_carries_pipl_art40():
    s = mapping.grading_system("v2")
    assert PIPL_ART40 not in s
    assert "Personal Information Protection Law" not in s


def test_chinese_example_is_present_first_and_answers_in_english():
    s = mapping.grading_system("v2")
    head = "WORKED EXAMPLES (real RDTII items with verified answers — TARGET :: SNIPPET → JSON):\n"
    assert s.index(head) + len(head) == s.index("P6-I2 :: '" + NEW_EXAMPLE)
    example = s[s.index(NEW_EXAMPLE):s.index("\n", s.index(NEW_EXAMPLE))]
    rationale = example[example.index('"rationale"'):]
    # the snippet is Chinese; the answer the example teaches is written in English
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in rationale)
    assert "Maps to P6-I2" in rationale


def test_snippet_language_rule_is_intact_in_every_version():
    for v in mapping.PROMPT_VERSIONS:
        s = mapping.grading_system(v)
        assert "8. LANGUAGE" in s
        assert "never rewrite it into English" in s
        assert "must be written in ENGLISH" in s
        assert "copy it character-for-character from the snippet" in s
    user = mapping._user_prompt(get_indicator("P6-I2"), _prov())
    assert "<SNIPPET_LANGUAGE>" in user
    assert "<SNIPPET>个人信息应当存储在境内。</SNIPPET>" in user     # snippet passed unchanged


def test_versions_differ_only_in_example_zero():
    v1, v2 = mapping.grading_system("v1"), mapping.grading_system("v2")
    assert PIPL_ART40 in v1 and NEW_EXAMPLE not in v1
    assert v1.replace(mapping._EXAMPLE_ZH["v1"], mapping._EXAMPLE_ZH["v2"]) == v2


def test_environment_override_and_unknown_version(monkeypatch):
    monkeypatch.setenv("GRADER_PROMPT_VERSION", "v1")
    assert mapping.grading_system() == mapping.grading_system("v1")
    monkeypatch.setenv("GRADER_PROMPT_VERSION", "v9")
    with pytest.raises(ValueError):
        mapping.grader_prompt_version()


class _FakeLLM:
    name = "fake"
    model_version = "fake-1"

    def __init__(self):
        self.systems = []

    def complete_json(self, system, user):
        self.systems.append(system)
        return {"relevant": True, "legal_match": 0.9, "scope_alignment": 1.0,
                "subsection": None, "rationale": "x"}


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_pipeline_grades_with_the_version_in_force_and_records_it(monkeypatch, version):
    monkeypatch.setenv("GRADER_PROMPT_VERSION", version)
    llm = _FakeLLM()
    out = mapping.map_provisions(run_id="t", provisions=[_prov()], pillar=6,
                                 indicators=get_indicators(6)[1:2], llm=llm, top_k=5,
                                 log=lambda *_: None)
    assert mapping.grading_system(version) in llm.systems
    log = out[0].retrieval_log
    assert f"grader prompt {version}" in log
    assert log[-1].startswith("shortlist rank=")      # stage ledger and [rank] read it last


def test_replacement_example_is_not_a_gold_answer():
    """Runs only where the private gold sources are present; nothing from them is stored here."""
    from backend.eval.gold_items import GoldSourceUnavailable, load_gold_items
    try:
        items = load_gold_items("panel") + load_gold_items("benchmark")
    except GoldSourceUnavailable:
        pytest.skip("gold sources not available in this checkout")
    for it in items:
        blob = " ".join(it.law_names + it.urls).lower()
        assert "汽车数据" not in blob and "automobile data" not in blob, it.item_id
