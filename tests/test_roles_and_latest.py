"""Two interfaces over one store: account roles, the researcher's "latest result", and the
admin's reading of reviewer decisions.

Every test points the storage engine at a throwaway SQLite file, so nothing here touches
outputs/veritrade.db.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text

from backend.storage import engine as eng_mod
from backend.storage import verdicts

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def store(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{(tmp_path / 'roles.db').as_posix()}", future=True)
    monkeypatch.setattr(eng_mod, "_engine", eng)
    monkeypatch.setattr(verdicts, "_ready", False)
    yield eng
    eng.dispose()


# ───────────────────────────── roles ─────────────────────────────
def test_existing_database_migrates_and_existing_accounts_become_admin(store):
    # A users table as it shipped before roles existed — no `role` column.
    with store.begin() as c:
        c.execute(text("CREATE TABLE users (user_id VARCHAR PRIMARY KEY, email VARCHAR NOT NULL "
                       "UNIQUE, name VARCHAR, organisation VARCHAR, password_hash VARCHAR, "
                       "auth_provider VARCHAR, created_at DATETIME, last_login_at DATETIME, "
                       "is_active INTEGER)"))
        c.execute(text("INSERT INTO users (user_id, email, name, auth_provider, is_active) "
                       "VALUES ('usr-old', 'old@example.org', 'Old', 'password', 1)"))
    eng_mod.init_schema()
    from backend import auth
    u = auth.get_user("usr-old")
    assert u.role == auth.ADMIN and u.is_admin
    eng_mod.init_schema()                       # idempotent: a second boot changes nothing
    assert auth.get_user("usr-old").role == auth.ADMIN


def test_new_accounts_default_to_researcher(store):
    from backend import auth
    a = auth.sign_up("new@example.org", "a-long-password", "New")
    assert a.role == auth.RESEARCHER and not auth.can_run(a)
    assert auth.sign_in("new@example.org", "a-long-password").role == auth.RESEARCHER
    g = auth.sign_in_with_google("g@example.org", "G")
    assert g.role == auth.RESEARCHER


def test_set_role_and_cli(store, capsys):
    from backend import auth
    from backend.auth import roles
    auth.sign_up("r@example.org", "a-long-password")
    assert roles.main(["set", "r@example.org", "admin"]) == 0
    assert auth.get_user_by_email("r@example.org").is_admin
    assert roles.main(["list"]) == 0
    assert "admin" in capsys.readouterr().out
    assert roles.main(["set", "nobody@example.org", "admin"]) == 1
    with pytest.raises(auth.AuthError):
        auth.set_role("r@example.org", "superuser")


def test_unknown_or_missing_role_reads_as_researcher(store):
    from backend import auth
    auth.sign_up("x@example.org", "a-long-password")
    with store.begin() as c:
        c.execute(text("UPDATE users SET role = NULL WHERE email = 'x@example.org'"))
    assert auth.get_user_by_email("x@example.org").role == auth.RESEARCHER
    assert auth.normalise_role("ADMIN ") == auth.ADMIN
    assert auth.normalise_role("root") == auth.RESEARCHER


def test_demo_mode_is_admin(monkeypatch):
    from backend.config import settings
    from frontend import auth_ui
    monkeypatch.setattr(settings, "auth_enabled", False)
    assert auth_ui.require_user().is_admin


# ───────────────────────────── latest result ─────────────────────────────
def _mapping(run_id, pillar=6, ind="P6-I4", economy="SG", n=0):
    from backend.schemas import DiscoveryTag, EvidenceMapping, ReviewStatus
    return EvidenceMapping(
        mapping_id=f"{run_id}-{ind}-{n}", run_id=run_id, economy=economy, pillar=pillar,
        indicator_id=ind, provision_id=f"p{n}", law_name="Personal Data Protection Act 2012",
        article_section="Section 26", verbatim_snippet="An organisation shall not transfer...",
        source_url="https://sso.agc.gov.sg/Act/PDPA2012", mapping_rationale="conditional transfer",
        confidence_score=0.9, discovery_tag=DiscoveryTag.NEW,
        review_status=ReviewStatus.AUTO_ACCEPTED)


def _run(run_id, economy, pillars, started, finished, rows):
    from backend.storage import db
    db.start_run(run_id, economy, pillars, started, "markitdown", "openrouter", "m")
    if finished:
        with eng_mod.get_engine().begin() as c:
            c.execute(eng_mod.runs.update().where(eng_mod.runs.c.run_id == run_id)
                      .values(finished_at=finished, meta_json=json.dumps(
                          {"run_id": run_id, "economy": economy, "pillars": pillars,
                           "started_at": started, "finished_at": finished})))
    for m in rows:
        db.save_mapping(m)


def test_latest_result_picks_newest_completed_run_with_rows_for_the_pillar(store):
    from backend.storage import db
    db.init_db()
    _run("run-old", "SG", [6], "2026-12-01T10:00:00", "2026-12-01T10:20:00",
         [_mapping("run-old")])
    _run("run-mid", "SG", [6, 7], "2026-12-10T10:00:00", "2026-12-10T10:30:00",
         [_mapping("run-mid"), _mapping("run-mid", pillar=7, ind="P7-I1", n=1)])
    # newer, but only pillar 7 → does not replace the pillar-6 answer
    _run("run-p7", "SG", [7], "2026-12-15T10:00:00", "2026-12-15T10:10:00",
         [_mapping("run-p7", pillar=7, ind="P7-I2")])
    # newest of all, but never finished (crashed half-way) → ignored
    _run("run-crash", "SG", [6], "2026-12-18T10:00:00", None, [_mapping("run-crash")])
    # another economy's newer pillar-6 run → ignored
    _run("run-au", "AU", [6], "2026-12-17T10:00:00", "2026-12-17T10:10:00",
         [_mapping("run-au", economy="AU")])

    run, rows = db.latest_result("SG", 6)
    assert run["run_id"] == "run-mid"
    assert [m.pillar for m in rows] == [6]          # only the topic asked for
    assert db.latest_run_for("SG", 7)["run_id"] == "run-p7"
    assert db.latest_result("MY", 6) == (None, [])  # never run: the empty state


# ───────────────────────────── researcher surface ─────────────────────────────
def test_researcher_surface_has_no_run_or_engine_controls():
    from frontend import researcher
    s = researcher.surface("researcher")
    assert s["tabs"] == ("Results", "Download")
    assert not any(s[k] for k in ("can_run", "home_screens", "engines", "run_log", "cost",
                                  "past_runs", "ocr_panel"))
    a = researcher.surface("admin")
    assert "Engines" in a["tabs"] and a["can_run"]
    assert "ask your administrator" in researcher.empty_state_html("MY", 6).lower()


# ───────────────────────────── admin: reviewer decisions ─────────────────────────────
def _row(**kw):
    base = dict(economy="CN", source_url="https://www.cac.gov.cn/a", article_section="第十五条",
                indicator_id="P7-I1", verbatim_snippet="个人有权撤回其同意。",
                law_name="个人信息保护法", run_id="r1", mapping_id="m1")
    base.update(kw)
    return SimpleNamespace(**base)


def test_decision_filters_and_counts(store):
    from frontend import decisions
    from datetime import datetime, timezone
    d1 = datetime(2026, 12, 10, 9, tzinfo=timezone.utc)
    d2 = datetime(2026, 12, 18, 23, 30, tzinfo=timezone.utc)
    verdicts.record(_row(), "accept", reviewer_id="u1", reviewer_name="Ann", when=d1)
    verdicts.record(_row(), "reject", reason="quote is from the 2018 version",
                    reviewer_id="u2", reviewer_name="Bao", when=d2)     # supersedes
    verdicts.record(_row(indicator_id="P6-I4", verbatim_snippet="不得向境外提供"), "reject",
                    reason="definition only", reviewer_id="u1", reviewer_name="Ann", when=d1)

    cur = verdicts.list_verdicts(**decisions.filters_to_kwargs())
    assert len(cur) == 2 and {r["verdict"] for r in cur} == {"reject"}
    every = verdicts.list_verdicts(**decisions.filters_to_kwargs(current_only=False))
    assert len(every) == 3
    ann = verdicts.list_verdicts(**decisions.filters_to_kwargs(reviewer="u1", current_only=False))
    assert {r["reviewer_name"] for r in ann} == {"Ann"} and len(ann) == 2
    # `until` is a whole day: a decision at 23:30 on the 18th is inside "until 18 Dec"
    upto = verdicts.list_verdicts(**decisions.filters_to_kwargs(
        since=date(2026, 12, 18), until=date(2026, 12, 18)))
    assert [r["reason"] for r in upto] == ["quote is from the 2018 version"]
    only_ind = verdicts.list_verdicts(**decisions.filters_to_kwargs(indicator="P6-I4"))
    assert [r["indicator_id"] for r in only_ind] == ["P6-I4"]

    table = decisions.counts_by_indicator(every)
    assert table.set_index("Indicator").loc["7.1"].tolist() == [1, 1]
    assert decisions.reviewers(every) == {"u2": "Bao", "u1": "Ann"}
    assert "2018 version" in decisions.rejection_html(cur[0]) or \
        "definition only" in decisions.rejection_html(cur[0])


# ───────────────────────────── the app, as each role ─────────────────────────────
@pytest.fixture()
def _restore_main():
    """AppTest swaps sys.modules['__main__'] and never puts it back (see test_engine_compare)."""
    import sys
    saved = sys.modules["__main__"]
    yield
    sys.modules["__main__"] = saved


def _app(monkeypatch, role):
    from backend import auth
    from backend.pipeline import orchestrator, retrieval
    from frontend import auth_ui
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(retrieval, "start_preload", lambda: None)
    calls = []
    monkeypatch.setattr(orchestrator, "run_pipeline", lambda *a, **k: calls.append(1))
    user = auth.User(user_id=f"u-{role}", email=f"{role}@example.org", name=role, role=role)
    monkeypatch.setattr(auth_ui, "require_user", lambda: user)
    monkeypatch.setattr(auth_ui, "account_control", lambda u: None)
    at = AppTest.from_file(str(ROOT / "frontend" / "app.py"), default_timeout=120)
    return at, calls


def test_researcher_app_has_no_run_controls_and_cannot_start_a_run(store, monkeypatch, _restore_main):
    from backend.storage import db
    db.init_db()
    _run("run-sg", "SG", [6], "2026-12-10T10:00:00", "2026-12-10T10:30:00", [_mapping("run-sg")])
    at, calls = _app(monkeypatch, "researcher")
    at.session_state["economy"], at.session_state["pillar"] = "SG", 6
    at.session_state["run_requested"] = True          # a crafted widget state
    at.run()
    assert not at.exception, at.exception
    assert calls == []                                 # the pipeline was never started
    labels = [b.label for b in at.button]
    assert not any("Run" in lab for lab in labels), labels
    assert "New analysis" not in labels
    assert [t.label for t in at.tabs] == ["Results", "Download"]
    # no Run / Live test / Engines / Coverage screens (segmented controls are button groups)
    assert not [g for g in at.get("button_group") if g.key in ("home_mode", "where_to_look")]
    assert "Run analysis" not in " ".join(m.value for m in at.markdown)
    assert [s.label for s in at.selectbox][:2] == ["Country", "Topic"]

    # A pair never run → the plain empty state, nothing else.
    at.session_state["economy"] = "MY"
    at2, _ = _app(monkeypatch, "researcher")
    at2.session_state["economy"], at2.session_state["pillar"] = "MY", 6
    at2.run()
    assert not at2.exception, at2.exception
    assert any("No analysis has been run" in m.value for m in at2.markdown)
    assert not at2.tabs


def test_admin_app_keeps_the_start_screens_and_adds_reviewer_decisions(store, monkeypatch, _restore_main):
    at, _ = _app(monkeypatch, "admin")
    at.run()
    assert not at.exception, at.exception
    modes = [g for g in at.get("button_group") if g.key == "home_mode"]
    assert modes and modes[0].options == ["Run", "Live test", "Engines", "Coverage",
                                          "Reviewer decisions"]
    # the admin's Run screen still has its run control
    assert any(b.label == "Run analysis" for b in at.button), [b.label for b in at.button]


def test_admin_reviewer_decisions_screen_renders(store, monkeypatch, _restore_main):
    from datetime import datetime, timezone
    verdicts.record(_row(), "reject", reason="quote is from the 2018 version",
                    reviewer_id="u2", reviewer_name="Bao",
                    when=datetime(2026, 12, 18, tzinfo=timezone.utc))
    at, _ = _app(monkeypatch, "admin")
    at.session_state["home_mode"] = "decisions"
    at.run()
    assert not at.exception, at.exception
    text_ = " ".join(m.value for m in at.markdown)
    assert "Rejected, with reasons" in text_ and "2018 version" in text_
    assert [b.label for b in at.get("download_button")] == ["Download these decisions (CSV)"]
