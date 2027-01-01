"""tools/measured_run.py: the grading host's rules, checked without a host."""
from __future__ import annotations

import time

import pytest

from backend.providers.llm_base import LLMTerminalError
from tools import measured_run as mr


class _Refused(Exception):
    pass


def _guard(clock=lambda: True):
    return mr.HostGuard(LLMTerminalError, lambda e: isinstance(e, _Refused), {"G": "grading"}, clock,
                        sleep=lambda _s: None)


def test_a_request_is_sent_again_and_only_the_fourth_failure_stops_the_run():
    g, sent = _guard(), []

    def call(_s, u):
        sent.append(u)
        raise _Refused("no route")
    f = g.wrap(call)
    for _ in range(3):
        with pytest.raises(LLMTerminalError):
            f("G", "u")
    assert sent == ["u"] * 4 and g.halted == "connection"
    assert g.sent == {"grading": 4} and g.failed == {"grading": 1} and g.retried == {"grading": 3}


def test_one_lost_answer_costs_nothing_but_a_retry():
    answers = iter([_Refused("timed out"), {"ok": 1}])

    def call(_s, _u):
        x = next(answers)
        if isinstance(x, Exception):
            raise x
        return x
    g = _guard()
    assert g.wrap(call)("G", "u") == {"ok": 1}
    assert not g.halted and not g.failed and g.retried == {"grading": 1}


def test_other_failures_are_counted_and_do_not_stop_the_run():
    answers = iter([ValueError("bad request"), {"_parse_error": True}, {"ok": 1}])

    def call(_s, _u):
        x = next(answers)
        if isinstance(x, Exception):
            raise x
        return x
    g = _guard()
    f = g.wrap(call)
    with pytest.raises(ValueError):
        f("G", "u")
    assert f("G", "u") == {"_parse_error": True} and f("?", "u") == {"ok": 1}
    assert not g.halted and g.failed == {"grading": 2} and g.sent == {"grading": 2, "other": 1}


def test_nothing_is_sent_once_the_window_has_closed():
    g = _guard(clock=lambda: False)
    with pytest.raises(LLMTerminalError):
        g.wrap(lambda *_: pytest.fail("sent"))("G", "u")
    assert g.halted == "window" and not g.sent
    assert [mr.window_open(h, day=4) for h in (17, 18, 23, 0, 6, 7)] == [False, True, True, True, True, False]


def test_no_economy_starts_too_late():
    at = lambda h, m: time.struct_time((2026, 1, 1, h, m, 0, 0, 0, 0))  # noqa: E731
    assert mr.may_start("05:30", at(18, 0)) and mr.may_start("05:30", at(5, 29))
    assert not mr.may_start("05:30", at(5, 30)) and not mr.may_start("05:30", at(12, 0))


def test_the_host_is_open_all_weekend():
    assert all(mr.window_open(12, day=d) for d in (5, 6)) and not mr.window_open(12, day=0)
    on = lambda d, h: time.struct_time((2026, 1, 1, h, 0, 0, d, 0, 0))  # noqa: E731
    assert mr.may_start("05:30", on(5, 12)) and mr.may_start("05:30", on(6, 12))
    assert not mr.may_start("05:30", on(0, 6))


def _night(codes, up=True):
    codes, waits, seen = iter(codes), [], []

    def start(ec):
        seen.append(ec)
        return next(codes)
    out = mr.run_night(["A", "B", "C"], "05:30", start, probe_=lambda: up, sleep=waits.append,
                       allowed=lambda _t: True)
    return out, seen, waits


def test_the_night_resumes_an_economy_three_times_before_it_ends():
    c = mr.EXIT_CONNECTION
    out, seen, waits = _night([0, c, 0, c, c, 0])
    assert seen == ["A", "B", "B", "C", "C", "C"] and waits == [600] * 3
    assert out["B"] == "done after 1 resume(s)" and out["C"] == "done after 2 resume(s)"
    out, seen, _w = _night([c] * 4)
    assert seen == ["A"] * 4 and out["A"].startswith("halted") and out["B"].startswith("not started")
    out, seen, waits = _night([c], up=False)             # the host never comes back
    assert seen == ["A"] and len(waits) == 3 and out["A"].startswith("halted")


def test_a_failed_economy_does_not_stop_the_others():
    assert _night([1, 0, 0])[0] == {"A": "failed (exit 1)", "B": "done", "C": "done"}


def test_lost_calls_are_read_from_the_last_attempt():
    first = "[measured] A started\n[warn] 9 of 90 LLM call(s) failed\n[measured] A HALTED\n"
    last = "[measured] A started\n[warn] 2 of 90 LLM call(s) failed\n[warn] absence step: 1 call(s)\n"
    assert mr.lost_calls(first + last + "[measured] A done") == 3


def test_a_skipped_host_is_never_asked_and_the_gap_is_logged_once(monkeypatch):
    from backend.pipeline import robots
    asked, lines = [], []
    monkeypatch.setattr(robots, "allowed", lambda u, *a, **k: (asked.append(u), (True, ""))[1])
    mr.skip_hosts(["files.example"], lines.append)
    for _ in range(2):
        assert robots.allowed("https://files.example/a.pdf", "ua")[0] is False
    assert robots.allowed("https://www.files.example/a.pdf")[0] is True     # exact names only
    assert asked == ["https://www.files.example/a.pdf"]
    assert len(lines) == 1 and lines[0].startswith("[gap]")


def test_only_a_refusal_by_a_listing_host_stops_the_run():
    hosts = ["list.example", "some_api"]
    assert mr.refused_by("[portal] 403 len=54 (attempt 1/2) https://list.example/x", hosts)
    assert mr.refused_by("[some_api] search 'a' -> HTTP 429", hosts) == "some_api"
    assert mr.refused_by("[portal] BOT CHALLENGE (202, 9 bytes) x https://list.example/", hosts)
    assert mr.refused_by("[fetch] fetched via x (status 202): https://list.example/a", hosts)
    assert not mr.refused_by("[portal] 403 len=54 (attempt 1/2) https://other.example/x", hosts)
    assert not mr.refused_by("[portal] 404 len=403 (attempt 1/2) https://list.example/x", hosts)
    assert not mr.refused_by("[fetch] ok 403 rows https://list.example/x", hosts)


def test_an_economy_with_nothing_read_is_not_done_and_the_night_goes_on():
    done = mr.run_night(["AA", "BB"], "05:30", {"AA": mr.EXIT_NOTHING_READ, "BB": 0}.get,
                        allowed=lambda _t: True)
    assert done["AA"].startswith("not run") and done["BB"] == "done"


def test_the_parent_kills_a_run_over_the_memory_limit_and_reports_a_normal_exit(tmp_path):
    import sys
    with (tmp_path / "log").open("w") as f:
        big = [sys.executable, "-c", "import time; x = bytearray(300_000_000); time.sleep(60)"]
        t0 = time.time()
        assert mr.run_watched(big, f, dict(mr.os.environ), 0.2, .1) == mr.EXIT_MEMORY
        assert time.time() - t0 < 30
        ok = [sys.executable, "-c", "import os, sys; sys.exit(int(os.environ['OMP_NUM_THREADS']))"]
        assert mr.run_watched(ok, f, dict(mr.os.environ), 2, .1) == mr.THREADS


def test_two_runs_share_the_hosts_places(tmp_path, monkeypatch):
    import threading
    import time as t
    monkeypatch.setenv("LLM_SLOTS_DIR", str(tmp_path / "slots"))
    lock, now, most = threading.Lock(), [0], [0]

    def call(system, user):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        t.sleep(0.03)
        with lock:
            now[0] -= 1
        return {"ok": 1}

    guards = [mr.HostGuard(RuntimeError, lambda e: False, clock=lambda: True, limit=3).wrap(call)
              for _ in range(2)]                       # as two processes would build them
    ts = [threading.Thread(target=guards[i % 2], args=("s", "u")) for i in range(16)]
    for x in ts:
        x.start()
    for x in ts:
        x.join(20)
    assert now[0] == 0 and 1 <= most[0] <= 3


def test_a_date_opened_by_the_owner_is_open_all_day_and_only_that_date(monkeypatch):
    import time
    from tools import measured_run as M
    holiday = time.strptime("2027-01-01 10:00", "%Y-%m-%d %H:%M")      # a Friday
    monday = time.strptime("2027-01-04 10:00", "%Y-%m-%d %H:%M")
    monkeypatch.delenv("HOST_OPEN_DATES", raising=False)
    assert not M.may_start("05:00", holiday)
    monkeypatch.setenv("HOST_OPEN_DATES", "2027-01-01")
    assert M.may_start("05:00", holiday) and not M.may_start("05:00", monday)
    monkeypatch.setattr(M.time, "localtime", lambda *a: holiday)
    assert M.window_open()
    monkeypatch.setattr(M.time, "localtime", lambda *a: monday)
    assert not M.window_open()
