"""L4 select (backend/corpus/select.py): deterministic, versioned, any pillar, no LLM/network.

Dense retrieval and the cross-encoder are switched off so these run without model weights;
what is tested is the seam (ordering, budget, storage, version tagging), not ranking quality,
which is measured against the panel's Database elsewhere (tools/sweep_retrieval.py)."""
from __future__ import annotations

import random

import pytest
from sqlalchemy import create_engine, select as sa_select

from backend.config import settings
from backend.corpus import select as l4
from backend.storage import engine as engine_mod

TRANSFER = ("A data user shall not transfer any personal data of a data subject to a place "
            "outside Malaysia unless the data subject has given consent to the transfer, or "
            "the place ensures an adequate level of protection.")
FILLER = ["The Minister may make regulations for carrying out the purposes of this Act.",
          "This Act may be cited as the Widgets Act and comes into operation on a date.",
          "A licence fee shall be paid annually at the rate prescribed by the Minister.",
          "Any person who contravenes this section commits an offence.",
          "The Board shall keep proper accounts of the fund in respect of each year."]


def _rows(n: int = 120, seed: int = 0) -> list[dict]:
    rnd = random.Random(seed)
    rows = []
    for i in range(n):
        text = TRANSFER if i == 37 else rnd.choice(FILLER) + f" (item {i})"
        rows.append({"provision_id": f"v{i % 7}@x::p{i}", "version_id": f"v{i % 7}@x",
                     "law_name": f"Synthetic Act {i % 7}", "law_number": str(100 + i % 7),
                     "article_section": f"Section {i}", "text": text,
                     "location_ref": None, "char_start": 0, "char_end": len(text)})
    return rows


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(settings, "dense_retrieval", "off")
    monkeypatch.setattr(settings, "cross_encoder", "off")


@pytest.fixture
def temp_db(monkeypatch, tmp_path):
    eng = create_engine(f"sqlite:///{(tmp_path / 'l4.db').as_posix()}", future=True)
    monkeypatch.setattr(engine_mod, "_engine", eng)
    return eng


def test_deterministic_whatever_the_row_order():
    rows = _rows()
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    a = l4.select_candidates(l4.to_provisions(rows, "MY"), ["P6-I4", "P7-I3"], k=20)
    b = l4.select_candidates(l4.to_provisions(shuffled, "MY"), ["P6-I4", "P7-I3"], k=20)
    assert a == b
    assert [c.rank for c in a["P6-I4"]] == list(range(1, len(a["P6-I4"]) + 1))


def test_on_topic_provision_ranks_first_and_k_is_respected():
    out = l4.select_candidates(l4.to_provisions(_rows(), "MY"), ["P6-I4"], k=10)["P6-I4"]
    assert 0 < len(out) <= 10
    assert out[0].provision_id.endswith("::p37")


def test_any_pillar_indicator_id_and_unknown_id():
    from backend.rdtii.indicators_wide import INDICATORS_WIDE
    wide = INDICATORS_WIDE[0].indicator_id               # a pillar outside 6-7
    out = l4.select_candidates(l4.to_provisions(_rows(), "MY"),
                               [wide, "P99-I9"], k=15)
    assert set(out) == {wide, "P99-I9"}
    assert len(out[wide]) <= 15
    assert out["P99-I9"] == []                            # undeclared id selects nothing
    # every pillar resolves to indicator ids
    for p in range(1, 13):
        assert isinstance(l4.indicator_ids_for(p), list)


def test_budget_grade_all_and_multiplier():
    k, why = l4.budget_k("MY", 50)
    assert k == 50 and "grade-all" in why
    k1, _ = l4.budget_k("MY", 60_000)
    k2, why2 = l4.budget_k("MY", 60_000, k_mult=2)
    assert k2 == 2 * k1 and "2x" in why2
    # grade-all returns every provision, tail included
    provs = l4.to_provisions(_rows(30), "MY")
    out = l4.select_candidates(provs, ["P6-I4"], k=len(provs))["P6-I4"]
    assert sorted(c.provision_id for c in out) == sorted(p.provision_id for p in provs)


def test_stored_with_version_and_reused_then_new_rows_when_params_change(temp_db, monkeypatch):
    provs = l4.to_provisions(_rows(), "MY")
    r1 = l4.select_economy("MY", ["P6-I4"], provisions=provs, k=12, log=lambda _m: None)
    assert r1["cached"] == [] and r1["selector_version"] == l4.SELECTOR_VERSION
    with temp_db.connect() as c:
        heads = c.execute(sa_select(l4.corpus_selection)).fetchall()
        n_c = c.execute(sa_select(l4.corpus_candidate)).fetchall()
    assert len(heads) == 1 and heads[0]._mapping["selector_version"] == l4.SELECTOR_VERSION
    assert heads[0]._mapping["n_candidates"] == len(n_c) == len(r1["candidates"]["P6-I4"])

    r2 = l4.select_economy("MY", ["P6-I4"], provisions=provs, k=12, log=lambda _m: None)
    assert r2["cached"] == ["P6-I4"] and r2["candidates"] == r1["candidates"]

    monkeypatch.setattr(settings, "hybrid_alpha", 0.5)   # a parameter change → new rows
    r3 = l4.select_economy("MY", ["P6-I4"], provisions=provs, k=12, log=lambda _m: None)
    assert r3["cached"] == [] and r3["params_key"] != r1["params_key"]
    with temp_db.connect() as c:
        assert len(c.execute(sa_select(l4.corpus_selection)).fetchall()) == 2


def test_added_provisions_change_the_corpus_key():
    a = l4.to_provisions(_rows(100), "MY")
    b = l4.to_provisions(_rows(101), "MY")
    assert l4.corpus_key(a) != l4.corpus_key(b)
    assert l4.corpus_key(a) == l4.corpus_key(l4.to_provisions(_rows(100), "MY"))
