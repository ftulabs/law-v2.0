"""Compare two models: what is counted for each pass, and the totals file."""
import pytest

from backend.export import live_note
from frontend import compare


class _Meta:
    def __init__(self, **kw):
        self.run_id = kw.get("run_id", "run-abc12345")
        self.model_version = kw.get("model", "m/one")
        self.llm_provider = "openrouter"
        self.cost = {"total_usd": kw.get("cost", 0.0289)}
        self.processing_time_seconds = kw.get("elapsed", 138.2)
        self.docs_discovered = kw.get("docs", 18)
        # The cell the organisers' template marks "must be 0" for the second pass.
        self.docs_fetched = kw.get("fetched", 18)
        self.provisions_extracted = kw.get("provs", 18)


class _Status:
    def __init__(self, v): self.value = v


class _Row:
    def __init__(self, ind, law, art, status="auto_accepted", tag="NEW"):
        self.indicator_id, self.law_name, self.article_section = ind, law, art
        self.review_status, self.discovery_tag = _Status(status), _Status(tag)


class _Result:
    def __init__(self, meta, rows): self.meta, self.mappings = meta, rows


def _run(slot, state, model="m/one", rows=None, **kw):
    rows = rows if rows is not None else [_Row("6.4", "DPDP Act 2023", "Section 16(1)")]
    compare.capture(state, slot, _Result(_Meta(model=model, **kw), rows),
                     "2026-10-15T09:00:00", "2026-10-15T09:02:18")


@pytest.fixture
def state():
    s = compare.new_state()
    s["brief"] = {"economy": "India", "code": "IN", "pillar": 6,
                  "task": "India, pillar 6, indicators 6.2 and 6.4"}
    return s


def test_capture_reads_the_run_and_asks_the_operator_for_nothing(state):
    """Start, end, elapsed and cost are all in the run already. Asking a human to copy them
    under time pressure only adds errors the code cannot make."""
    _run("A", state)
    r = state["runs"]["A"]
    assert r["elapsed_s"] == 138.2 and r["cost_usd"] == 0.0289
    assert r["documents"] == 18 and r["rows"] == 1


def test_placeholder_rows_are_not_counted_as_findings(state):
    """"No provision found" is an honest output and not a row we found."""
    _run("A", state, rows=[_Row("6.4", "DPDP Act 2023", "s.16"),
                           _Row("6.1", "No provision found", "N/A")])
    assert state["runs"]["A"]["rows"] == 1


def test_each_engine_gets_credit_for_what_only_it_found(state):
    """The comparison sheet's most interesting cell. Counting it by eye across two exports at
    speed is exactly the arithmetic the template says logging should remove."""
    _run("A", state, model="a/one", rows=[_Row("6.4", "L", "s.16"), _Row("6.2", "L", "s.9")])
    _run("B", state, model="b/two", rows=[_Row("6.4", "L", "s.16"), _Row("7.3", "L", "s.8")])
    assert state["runs"]["A"]["only"] == 1 and state["runs"]["B"]["only"] == 1


def test_the_short_note_reports_the_count_the_template_asks_for(state):
    """It asks for provisions "you believe absent from the 2025 baseline" — the NEW tag, which
    baseline.py now decides per provision rather than per law."""
    _run("A", state, rows=[_Row("6.4", "L", "s.16", tag="NEW"),
                           _Row("6.2", "L", "s.9", tag="KNOWN")])
    note = live_note.to_markdown(live_note.fields(state))
    assert "India" in note and "6.2 and 6.4" in note
    # The organisers' own section order, so a steward does not have to hunt for an answer.
    for heading in ("1 · The run", "2 · What came out", "3 · What worked", "4 · What broke",
                    "5 · What a reviewer should be cautious about",
                    "6 · Anything done by hand", "7 · Declaration"):
        assert heading in note, heading


def test_engine_comparison_is_quoted_csv(state):
    """Model ids contain slashes and the note contains commas; unquoted CSV would split them."""
    _run("A", state); _run("B", state, model="b/two")
    first = compare.engine_comparison(state).splitlines()[0]
    assert first.startswith('"Field","Engine A')


def test_every_declared_country_can_be_compared():
    from backend.schemas import FINAL_ROUND_LIST, LIVE_TEST_POOL, ROUND1_ECONOMIES
    from frontend import geo
    assert "TL" in FINAL_ROUND_LIST, "Timor-Leste is on the list and carries a bonus"
    assert set(LIVE_TEST_POOL) == set(FINAL_ROUND_LIST) | set(ROUND1_ECONOMIES)
    assert set(LIVE_TEST_POOL) <= {e["iso"] for e in geo.economies()}


# ── what the organisers' own template requires, and this file used to get wrong ──────
def test_the_second_pass_must_fetch_nothing(state):
    """The template's comparison table has one cell with an instruction printed in it:
    "Documents fetched during this pass — must be 0" for engine B. Two live crawls minutes
    apart differ in what the portal served, so a second pass that re-fetches measures the
    weather rather than the engine."""
    _run("A", state, model="a/one", fetched=18)
    _run("B", state, model="b/two", fetched=0)
    assert state["runs"]["B"]["fetched"] == 0
    csv = compare.engine_comparison(state)
    assert "Documents fetched during this pass" in csv
    note = live_note.to_markdown(live_note.fields(state))
    assert "fetched nothing" in note


def test_a_second_pass_that_did_fetch_is_called_out(state):
    """Silence here would let a broken comparison be handed in as a good one."""
    _run("A", state, model="a/one", fetched=18)
    _run("B", state, model="b/two", fetched=7)
    assert "not engine-isolated" in live_note.to_markdown(live_note.fields(state))


def test_the_comparison_states_the_difference_not_just_two_columns(state):
    """A column each leaves the reader doing the arithmetic the tool already did."""
    _run("A", state, model="a/one", cost=0.40, fetched=18)
    _run("B", state, model="b/two", cost=0.25, fetched=0)
    csv = compare.engine_comparison(state)
    assert "Difference" in csv and "-0.1500" in csv
    html = compare.table_html(state)
    assert "B minus A" in html
    assert "0.15" in html.split("Cost, US$", 1)[1]


def test_both_engines_are_switchable_from_the_interface(state):
    """"Engine swap should be UI-driven, not code-level." A declaration that can only be read
    back fails the criterion it was written for — on the day a declared model can be
    rate-limited and the steward has to watch the switch happen."""
    assert set(state["engines"]) == {"A", "B"}
    for slot in ("A", "B"):
        assert state["engines"][slot]["provider"] and state["engines"][slot]["model"]


def test_the_declared_pair_comes_from_configuration_not_from_this_screen():
    """So the README, the run record and the interface cannot disagree about what was
    declared on 30 September."""
    from backend.config import settings

    s = compare.new_state()
    assert s["engines"]["A"]["model"] == settings.declared_engine_a_model
    assert s["engines"]["B"]["model"] == settings.declared_engine_b_model


def test_the_declared_pair_is_one_open_weight_and_one_closed_model():
    from backend.config import settings
    assert settings.declared_engine_a_model == "deepseek/deepseek-v4-flash"
    assert settings.declared_engine_b_model == "google/gemini-3.7-flash"


def test_a_key_typed_for_a_provider_never_enters_the_comparison(monkeypatch):
    import streamlit as st
    from frontend import enginebench, runner
    monkeypatch.setattr(st, "session_state", {"engine_keys": {"openrouter": "sk-or-typed"}})
    assert enginebench.key_for("openrouter") == "sk-or-typed"
    assert enginebench.key_for("anthropic") is None
    p = runner.Pass("A", "openrouter", "m/one", "sk-or-typed")
    assert "sk-or-typed" not in repr(p)
    assert "sk-or-typed" not in str(compare.new_state("IN", 6, [p]))


def test_the_answer_comes_first_in_one_sentence():
    s = {"provisions": 10, "identical": 7}
    assert compare.verdict_line(s) == "The two models agree fully on 7 of 10 provisions"
    assert "all 10" in compare.verdict_line({"provisions": 10, "identical": 10})
    assert "Neither" in compare.verdict_line({"provisions": 0, "identical": 0})
