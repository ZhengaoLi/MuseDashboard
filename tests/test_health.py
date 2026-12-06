"""What the server can notice by arithmetic: automations that failed or stopped firing, and events that overlap."""
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import health
from app.schema import LOCAL

TOKEN = "test-token-0123456789abcdef"
M = {"Authorization": "Bearer " + TOKEN}
NOW = time.time()


def iso(sec):
    return datetime.fromtimestamp(NOW + sec, LOCAL).isoformat(timespec="seconds")


def auto(i, **kw):
    return {"id": i, "name": i, **kw}


def test_failed_is_reported_paused_is_not():
    out = health.automation_problems([auto("f", status="failed", kind="daily"), auto("p", status="paused", kind="daily", next_run=iso(-5 * 86400))], NOW)
    assert [(x["id"], x["problem"]) for x in out] == [("f", "failed")]


def test_a_daily_task_that_did_not_fire_is_missed_only_after_its_grace():
    on_time = auto("a", status="ok", kind="daily", last_run=iso(-86400 + 600), next_run=iso(-600))        # 10 min late: inside the grace
    late = auto("b", status="ok", kind="daily", last_run=iso(-2 * 86400), next_run=iso(-3 * 3600))         # 3 h late
    out = health.automation_problems([on_time, late], NOW)
    assert [(x["id"], x["problem"]) for x in out] == [("b", "missed")]


def test_running_and_unscheduled_are_left_alone():
    out = health.automation_problems([auto("r", status="running", kind="always", next_run=iso(-9999)), auto("n", status="ok", kind="daily")], NOW)
    assert out == []


def test_a_finished_one_off_is_not_a_problem_but_one_that_never_fired_is():
    out = health.automation_problems([auto("done", status="paused", kind="once", next_run=iso(-86400)),
                                      auto("never", status="ok", kind="once", next_run=iso(-8 * 3600)),
                                      auto("soon", status="ok", kind="once", next_run=iso(-3600))], NOW)
    assert [x["id"] for x in out] == ["never"]


def ev(i, start, end=None, **kw):
    return {"id": i, "title": i, "start": iso(start), **({"end": iso(end)} if end is not None else {}), **kw}


def test_overlap_and_same_start_clash_but_back_to_back_does_not():
    out = health.clashes([ev("class", 3600, 7200), ev("run", 5400, 6000), ev("next", 7200, 9000), ev("noend1", 20000), ev("noend2", 20000)], NOW)
    pairs = {(c["a"], c["b"]) for c in out}
    assert pairs == {("class", "run"), ("noend1", "noend2")}


def test_cancelled_declined_merged_dateonly_and_past_never_clash():
    base = ev("base", 3600, 7200)
    others = [ev("c", 4000, 6000, status="cancelled"), ev("n", 4000, 6000, attendance="not_going"), ev("m", 4000, 6000, merged_into="base"),
              {"id": "d", "title": "d", "start": datetime.fromtimestamp(NOW + 3600, LOCAL).date().isoformat()}, ev("p", -7200, -3600)]
    assert health.clashes([base] + others, NOW) == []


def test_same_title_is_marked_as_a_possible_duplicate():
    out = health.clashes([dict(ev("x", 3600, 7200), title="Defense"), dict(ev("y", 3600, 7200), title="Defense")], NOW)
    assert len(out) == 1 and out[0]["same_title"] is True


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", "human-token-0123456789abcdef")
    from app.main import app
    with TestClient(app) as cl:
        yield cl


def test_state_carries_the_health_block(c):
    r = c.post("/api/update", json={"schedule": [{"id": "e1", "title": "Class", "start": iso(3600), "end": iso(7200)}, {"id": "e2", "title": "Run", "start": iso(5400), "end": iso(6000)}],
                                    "automations": [{"id": "au1", "name": "Mail check", "kind": "daily", "status": "failed"}]}, headers=M)
    assert r.status_code == 200, r.text
    h = c.get("/api/state").json()["health"]
    assert [x["id"] for x in h["automations"]] == ["au1"] and h["automations"][0]["problem"] == "failed"
    assert len(h["clashes"]) == 1 and {h["clashes"][0]["a"], h["clashes"][0]["b"]} == {"e1", "e2"}
