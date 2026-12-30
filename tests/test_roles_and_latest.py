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
def test_researcher_surface_has_no_run_controls():
    from frontend import researcher
    s = researcher.surface("researcher")
    assert s == {"tabs": ("Matrix", "Extended reference", "Download"), "can_run": False}
    assert researcher.surface("admin")["can_run"]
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


def _app(monkeypatch, role, section=None):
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
    if section:
        from frontend import nav
        from streamlit.util import calc_hash
        at._page_hash = calc_hash(nav.ADMIN_SECTIONS[section][2])
    return at, calls


def _text(at):
    return " ".join(m.value for m in at.markdown)


def test_each_role_has_its_own_sections_and_lands_on_the_first():
    from frontend import nav
    admin, res = nav.sections("admin"), nav.sections("researcher")
    assert [s[0] for s in admin.values()] == [
        "Overview", "Run an analysis", "Results", "Compare two models", "Law library",
        "Reviewer decisions",
        "Engines and settings", "Accounts"]
    assert list(res) == ["arrive", "results"]
    assert next(iter(admin.values()))[2] == next(iter(res.values()))[2] == ""
    assert nav.sections("anything else") is res


@pytest.mark.parametrize("section", ["run", "compare", "engines", "accounts", "decisions"])
def test_an_admin_address_typed_by_a_researcher_opens_nothing_of_the_admins(
        section, store, monkeypatch, _restore_main):
    at, calls = _app(monkeypatch, "researcher", section)
    at.run()
    assert not at.exception, at.exception
    labels = [b.label for b in at.button]
    assert "Run analysis" not in labels and "Run both models" not in labels, labels
    assert not at.dataframe and calls == []


def test_a_researcher_arrives_at_a_question_not_at_results(store, monkeypatch, _restore_main):
    """Signing in used to fill the screen with a matrix nobody had asked for."""
    from backend.storage import db
    db.init_db()
    _run("run-sg", "SG", [6], "2026-12-10T10:00:00", "2026-12-10T10:30:00", [_mapping("run-sg")])
    at, calls = _app(monkeypatch, "researcher")
    at.run()
    assert not at.exception, at.exception
    assert "Start with a country" in _text(at)
    assert not at.tabs and not at.radio and "Personal Data Protection Act" not in _text(at)

    # a country → its topics, still no result and still no button
    at.session_state["economy"] = "SG"
    at.run()
    assert [r.label for r in at.radio] == ["Topic"] and at.radio[0].value is None
    assert "Open the result" not in [b.label for b in at.button]

    # a topic → what is stored, in numbers, and one button
    at.radio[0].set_value(6).run()
    assert not at.exception, at.exception
    assert "Latest result" in _text(at) and "1 of 4" in _text(at)
    assert [b.label for b in at.button if b.key == "r_open"] == ["Open the result"]
    assert calls == []


def test_a_topic_never_run_says_so_and_offers_no_result(store, monkeypatch, _restore_main):
    at, _ = _app(monkeypatch, "researcher")
    at.session_state["economy"], at.session_state["pillar"] = "MY", 6
    at.run()
    assert not at.exception, at.exception
    assert "No analysis has been run" in _text(at)
    assert not at.tabs and "Open the result" not in [b.label for b in at.button]


def test_the_researcher_result_has_the_matrix_and_no_run_control(store, monkeypatch, _restore_main):
    from backend.storage import db
    db.init_db()
    _run("run-sg", "SG", [6], "2026-12-10T10:00:00", "2026-12-10T10:30:00", [_mapping("run-sg")])
    at, calls = _app(monkeypatch, "researcher", "results")
    at.session_state["economy"], at.session_state["pillar"] = "SG", 6
    at.run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Matrix", "Extended reference", "Download"]
    labels = [b.label for b in at.button]
    assert "Change country or topic" in labels
    assert not any("Run" in lab for lab in labels), labels
    assert calls == []


def test_extended_reference_is_read_and_moved_in_its_own_tab(store, monkeypatch, _restore_main):
    from backend.storage import db, verdicts
    db.init_db()
    rows = [_mapping("run-sg", n=n) for n in range(3)]
    for m in rows[1:]:
        m.evidence_role, m.evidence_role_reason = "reference", "It only mentions transfers."
        m.verbatim_snippet += m.mapping_id
    _run("run-sg", "SG", [6], "2026-12-10T10:00:00", "2026-12-10T10:30:00", rows)
    at, _ = _app(monkeypatch, "researcher", "results")
    at.session_state["economy"], at.session_state["pillar"] = "SG", 6
    at.run()
    assert not at.exception, at.exception
    section = [e for e in at.expander if "extended reference (2)" in e.label]
    assert section and not section[0].proto.expanded and "It only mentions transfers." in _text(at)
    # the only core row of the indicator cannot be moved out
    assert next(b for b in at.button if b.key == "to_ref_run-sg").disabled
    next(b for b in at.button if b.label == "Move to core evidence").click().run()
    assert not at.exception, at.exception
    assert [e for e in at.expander if "extended reference (1)" in e.label]
    assert not next(b for b in at.button if b.key == "to_ref_run-sg").disabled
    assert [r["verdict"] for r in verdicts.role_moves().values()] == ["core"]


def _cut_short(run_id, finished, state, reason, rows):
    """A finished run whose envelope says it did not read enough law (backend/run_reach.py)."""
    from backend.schemas import RunMeta, RunReach
    from backend.storage import db
    db.init_db()
    _run(run_id, "SG", [6], finished, finished, rows)
    db.finish_run(RunMeta(run_id=run_id, economy="SG", pillars=[6], started_at=finished,
                          finished_at=finished, reach=RunReach(state=state, reason=reason)))


def test_a_run_that_read_nothing_is_never_shown_as_a_result(store, tmp_path, monkeypatch, _restore_main):
    from backend.config import settings
    monkeypatch.setattr(settings, "output_dir", str(tmp_path))
    why = "Not run: portal unreachable (portal.test). No legal text was read."
    _cut_short("run-none", "2026-12-10T10:00:00", "not_run", why, [_mapping("run-none")])
    at, _ = _app(monkeypatch, "researcher", "results")
    at.session_state["economy"], at.session_state["pillar"] = "SG", 6
    at.run()
    assert not at.exception, at.exception
    assert "No analysis has been run" in _text(at) and not at.tabs
    # the administrator opens the run itself: the reason, and no matrix or download
    at, _ = _app(monkeypatch, "admin", "results")
    at.run()
    assert not at.exception, at.exception
    assert why in at.error[0].value and not at.tabs
    at, _ = _app(monkeypatch, "admin", "overview")
    at.run()
    assert not at.exception, at.exception
    assert why in _text(at) and "Every analysis finished" not in _text(at)


def test_a_run_the_portal_cut_short_carries_its_warning(store, tmp_path, monkeypatch, _restore_main):
    from backend.config import settings
    monkeypatch.setattr(settings, "output_dir", str(tmp_path))
    why = "Incomplete: 28 of 29 laws were not read (28 refused by the portal) (portal.test)."
    _cut_short("run-part", "2026-12-10T10:00:00", "incomplete", why, [_mapping("run-part")])
    for section in ("results", None):
        at, _ = _app(monkeypatch, "researcher", section)
        at.session_state["economy"], at.session_state["pillar"] = "SG", 6
        at.run()
        assert not at.exception, at.exception
        assert any(why in w.value and "unknown, not absent" in w.value for w in at.warning)


def test_the_run_service_refuses_a_researcher():
    """The screens hide the button; this is what holds if someone gets past them."""
    from backend import auth
    from frontend import runner
    who = auth.User(user_id="u-r", email="r@example.org", name="r", role=auth.RESEARCHER)
    with pytest.raises(PermissionError):
        runner.start(who, kind="run", economy="SG", pillars=[6],
                     passes=[runner.Pass("A", "mock", None, None)], ocr_provider="mock")
    assert runner.current(who) is None


@pytest.mark.parametrize("section", ["overview", "run", "results", "compare", "library", "decisions",
                                     "engines", "accounts"])
def test_every_admin_section_opens_on_an_empty_database(section, store, monkeypatch, _restore_main):
    at, calls = _app(monkeypatch, "admin", section)
    at.run()
    assert not at.exception, at.exception
    assert calls == []
    assert "Live test" not in _text(at) + " ".join(b.label for b in at.button)


def test_the_run_screen_has_one_run_button_and_names_its_engines(store, monkeypatch, _restore_main):
    at, _ = _app(monkeypatch, "admin", "run")
    at.run()
    labels = [b.label for b in at.button]
    assert labels.count("Run analysis") == 1 and "Change" in labels
    assert "Reads scans with" in _text(at)


def test_a_practice_run_over_a_stored_country_is_announced(store, monkeypatch, _restore_main):
    from backend.storage import db
    db.init_db()
    _run("run-sg", "SG", [6], "2026-12-10T10:00:00", "2026-12-10T10:30:00", [_mapping("run-sg")])
    at, _ = _app(monkeypatch, "admin", "run")
    at.session_state["economy"], at.session_state["use_samples"] = "SG", True
    at.run()
    assert any("practice run" in w.value for w in at.warning)


# ───────────────────────────── accounts ─────────────────────────────
def test_the_accounts_screen_changes_a_role_and_guards_the_last_admin(store):
    from backend import auth
    from frontend import accounts
    boss = auth.sign_up("boss@example.org", "a-long-password", "Boss")
    ann = auth.sign_up("ann@example.org", "a-long-password", "Ann")
    boss = auth.set_role("boss@example.org", auth.ADMIN)

    ok, why = accounts.change(boss.user_id, boss.email, auth.ADMIN, ann)
    assert not ok and "Only an administrator" in why
    ok, why = accounts.change(boss.user_id, boss.email, auth.RESEARCHER, boss)
    assert not ok and "your own role" in why
    with pytest.raises(auth.AuthError, match="only administrator"):
        auth.set_role("boss@example.org", auth.RESEARCHER)

    assert accounts.change(ann.user_id, ann.email, auth.ADMIN, boss)[0]
    assert auth.admin_count() == 2
    assert accounts.change(ann.user_id, ann.email, auth.RESEARCHER, boss)[0]
    assert auth.get_user(ann.user_id).role == auth.RESEARCHER


def test_the_first_admin_can_be_claimed_once(store):
    from backend import auth
    a = auth.sign_up("a@example.org", "a-long-password", "A")
    b = auth.sign_up("b@example.org", "a-long-password", "B")
    assert auth.admin_count() == 0
    assert auth.claim_first_admin(a.user_id).is_admin
    with pytest.raises(auth.AuthError):
        auth.claim_first_admin(b.user_id)
    assert not auth.get_user(b.user_id).is_admin


# ───────────────────────────── the checking queue ─────────────────────────────
def test_rows_to_check_are_counted_and_walked_once_each(store):
    from backend.schemas import ReviewStatus
    from backend.storage import db
    from frontend import results, stored
    db.init_db()
    rows = [_mapping("run-q", n=i) for i in range(4)]
    for m in rows[:3]:
        m.review_status = ReviewStatus.PENDING_REVIEW
        m.verbatim_snippet = f"quote {m.mapping_id}"
    _run("run-q", "SG", [6], "2026-12-10T10:00:00", "2026-12-10T10:30:00", rows)
    waiting = stored.queue(rows)
    assert len(waiting) == 3
    verdicts.record(waiting[1], "accept", reviewer_id="u1", reviewer_name="Ann")
    done = stored.decided(rows)
    assert done == {waiting[1].mapping_id}
    s = stored.status("SG", 6)
    assert (s.to_check, s.checked) == (2, 1)
    assert results.next_row(waiting, done) is waiting[0]
    assert results.next_row(waiting, done, after=waiting[0]) is waiting[2]   # skips the decided
    assert results.next_row(waiting, done, after=waiting[2]) is waiting[0]   # wraps round
    assert results.next_row(waiting, {m.mapping_id for m in waiting}) is None


def test_a_model_without_a_key_is_named_as_the_problem(monkeypatch):
    import streamlit as st
    from backend.config import settings
    from frontend import enginebench
    monkeypatch.setattr(st, "session_state", {})
    monkeypatch.setattr(settings, "openrouter_api_key", None)
    assert enginebench.problem("openrouter") == "OpenRouter has no API key."
    assert enginebench.problem("mock") is None


def test_admin_reviewer_decisions_screen_renders(store, monkeypatch, _restore_main):
    from datetime import datetime, timezone
    verdicts.record(_row(), "reject", reason="quote is from the 2018 version",
                    reviewer_id="u2", reviewer_name="Bao",
                    when=datetime(2026, 12, 18, tzinfo=timezone.utc))
    at, _ = _app(monkeypatch, "admin", "decisions")
    at.run()
    assert not at.exception, at.exception
    assert "2018 version" in _text(at)
    assert [b.label for b in at.get("download_button")] == ["Download these decisions (CSV)"]
