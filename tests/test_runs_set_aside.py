"""A run found invalid after it finished is moved under `not_a_result/`; its database row stays.

No tool may load or score it: not by the folder, not by the default search, not through the
database beside it, which still says "finished" (the Singapore run of 2026-12-22 does).
"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from backend import run_reach
from backend.schemas import RunMeta

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


@pytest.fixture
def folder(tmp_path):
    """outputs/rt: a good older SG run, and a newer one that was set aside."""
    rt = tmp_path / "outputs" / "rt"
    bad = rt / "not_a_result"
    bad.mkdir(parents=True)
    head = "Economy,Indicator ID,Law Name,Notes\n"
    for d, ts, rid in ((rt, "20261201-000000", "run-good"), (bad, "20261222-210842", "run-bad")):
        (d / f"SG_P67_{ts}.csv").write_text(head, encoding="utf-8")
        (d / f"SG_P67_{ts}.json").write_text(json.dumps(
            {"run": {"run_id": rid}, "mappings": []}), encoding="utf-8")
    (bad / "SG_P67_20261222-210842_calls.json").write_text("[]", encoding="utf-8")
    (bad / "broken.json").write_text("{", encoding="utf-8")
    c = sqlite3.connect(rt / "runs.db")
    c.execute("CREATE TABLE runs (run_id, economy, user_id, started_at, finished_at, meta_json)")
    c.execute("CREATE TABLE documents (run_id)")
    c.execute("CREATE TABLE mappings (run_id, mapping_json)")
    demo = sqlite3.connect(tmp_path / "demo.db")
    for (sql,) in c.execute("SELECT sql FROM sqlite_master").fetchall():
        demo.execute(sql)
    demo.commit()
    demo.close()
    for rid, at in (("run-good", "2026-12-01"), ("run-bad", "2026-12-22")):
        meta = RunMeta(run_id=rid, economy="SG", pillars=[6], started_at=at, docs_discovered=29,
                       provisions_extracted=900)            # stored before runs carried a reach
        c.execute("INSERT INTO runs VALUES (?,?,?,?,?,?)",
                  (rid, "SG", None, at, at, meta.model_dump_json()))
    c.commit()
    c.close()
    return rt


@pytest.fixture
def load_demo(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "")          # the tool sets it on import; put it back after
    monkeypatch.delitem(sys.modules, "load_demo", raising=False)
    import load_demo
    monkeypatch.setattr(load_demo, "DEMO", tmp_path / "demo.db")
    return load_demo


def test_the_folder_is_recognised_wherever_it_stands(folder):
    bad = folder / "not_a_result"
    assert run_reach.is_set_aside(bad) and run_reach.is_set_aside(bad / "x" / "SG.csv")
    assert not run_reach.is_set_aside(folder)
    assert not run_reach.is_set_aside(folder / "not_a_result_notes.csv")
    assert run_reach.set_aside_runs(folder) == {"run-bad"}


def test_the_demo_takes_the_good_run_though_the_database_lists_a_newer_one(folder, load_demo):
    assert load_demo.load(folder, ["SG"]) == ["run-good"]


def test_the_demo_refuses_the_folder_and_an_economy_with_nothing_else(folder, load_demo, monkeypatch):
    with pytest.raises(SystemExit, match="refused"):
        load_demo.load(folder / "not_a_result", ["SG"])
    # refused before the database is copied, too
    monkeypatch.setattr(sys, "argv", ["load_demo.py", str(folder / "not_a_result")])
    with pytest.raises(SystemExit, match="refused"):
        load_demo.main()
    assert not list(load_demo.DEMO.parent.glob("backup_*"))
    c = sqlite3.connect(folder / "runs.db")
    c.execute("DELETE FROM runs WHERE run_id='run-good'")
    c.commit()
    c.close()
    with pytest.raises(SystemExit, match="no finished and complete SG run"):
        load_demo.load(folder, ["SG"])


def test_the_ledgers_skip_it_by_default_and_refuse_it_by_name(folder, monkeypatch):
    import provision_scorecard as ps
    import stage_ledger as sl
    root = folder.parents[1]
    monkeypatch.setattr(sl, "ROOT_DIR", root)
    monkeypatch.setattr(ps, "ROOT_DIR", root)
    monkeypatch.delenv("VERITRADE_RUN_DIRS", raising=False)
    assert sl.find_runs(["SG"])["SG"][0].endswith("20261201-000000.csv")
    assert ps.newest("SG").endswith("20261201-000000.csv")
    bad = str(folder / "not_a_result")
    with pytest.raises(SystemExit, match="refused"):
        sl.find_runs(["SG"], [bad])
    monkeypatch.setenv("VERITRADE_RUN_DIRS", bad)
    with pytest.raises(SystemExit, match="refused"):
        ps.newest("SG")


def test_the_other_scorers_refuse_it_as_well(folder):
    import quote_coverage as qc
    import scorecard_round2 as sr
    bad = folder / "not_a_result"
    with pytest.raises(SystemExit, match="refused"):
        sr.main([str(bad / "SG_P67_20261222-210842.csv")])
    with pytest.raises(SystemExit, match="refused"):
        qc.rows_of(bad, latest=False)
    c = sqlite3.connect(folder / "runs.db")
    c.execute("INSERT INTO mappings VALUES ('run-bad', ?)", (json.dumps(
        {"law_name": "X", "verbatim_snippet": "x"}),))
    c.commit()
    c.close()
    assert qc.rows_of(folder / "runs.db", latest=True) == {"SG": []}
