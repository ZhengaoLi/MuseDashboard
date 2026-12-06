"""The wall display state: set by a click (server applies it at once) or by Muse; presentation only; expires; only a live thread can be shown."""
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, wall
from app.schema import LOCAL

TOKEN, HUMAN = "test-token-0123456789abcdef", "human-token-0123456789abcdef"
M, Hh = {"Authorization": "Bearer " + TOKEN}, {"Authorization": "Bearer " + HUMAN}


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", HUMAN)
    from app.main import app
    with TestClient(app) as cl:
        r = cl.post("/api/update", json={"threads": [{"id": "acl", "title": "ACL paper design", "area": "research", "status": "active"},
                                                    {"id": "other", "title": "Other", "area": "life", "status": "active"}],
                                         "queue": [{"id": "q1", "title": "Draft section 3", "thread": "acl"}]}, headers=M)
        assert r.status_code == 200, r.text
        yield cl


def show(c, thread="acl", **params):
    return c.post("/api/action", json={"type": "wall_show", "section": "threads", "id": thread, **({"params": params} if params else {})}, headers=Hh)


def wall_state(c):
    return c.get("/api/state").json()["wall"]


def test_default_is_the_overview(c):
    assert wall_state(c) == {"mode": "overview"}


def test_a_click_sets_the_wall_at_once_and_is_not_a_request_to_muse(c):
    r = show(c); assert r.status_code == 200 and r.json()["wall"]["thread"] == "acl"
    w = wall_state(c); assert w["mode"] == "focus" and w["thread"] == "acl" and w["set_by"] == "human" and w["task"] is None
    st = c.get("/api/state").json()
    assert st["actions"] == [] and st["unseen_actions"] == 0                        # Muse has nothing to process: it is display state only
    assert show(c, task="q1").json()["wall"]["task"] == "q1"


def test_clear_returns_to_the_overview_and_is_idempotent(c):
    show(c)
    for _ in range(2):
        r = c.post("/api/action", json={"type": "wall_clear", "section": "threads", "id": "acl"}, headers=Hh); assert r.status_code == 200
    assert wall_state(c) == {"mode": "overview"}


def test_unknown_archived_and_wrong_section_are_refused(c):
    assert show(c, "nope").status_code == 404
    assert show(c, task="nope").status_code == 404
    assert c.post("/api/action", json={"type": "wall_show", "section": "queue", "id": "q1"}, headers=Hh).status_code == 422
    c.post("/api/update", json={"threads": [{"id": "other", "status": "done"}]}, headers=M)
    assert show(c, "other").status_code == 422


def test_a_click_needs_the_human_token(c):
    body = {"type": "wall_show", "section": "threads", "id": "acl"}
    assert c.post("/api/action", json=body).status_code == 401
    assert c.post("/api/action", json=body, headers=M).status_code == 401           # Muse's token cannot click
    assert wall_state(c)["mode"] == "overview"


def test_it_falls_back_when_the_thread_is_finished_or_the_time_is_up(c):
    show(c)
    c.post("/api/update", json={"threads": [{"id": "acl", "status": "done"}]}, headers=M)
    assert wall_state(c)["mode"] == "overview"
    c.post("/api/update", json={"threads": [{"id": "acl", "status": "active"}]}, headers=M)
    assert wall_state(c)["mode"] == "focus"                                          # still stored, thread is back
    conn = db.connect(); d = json.loads(conn.execute("SELECT value FROM meta WHERE key='wall'").fetchone()["value"])
    d["expires_at"] = (datetime.now(LOCAL) - timedelta(minutes=1)).isoformat(timespec="seconds")
    conn.execute("UPDATE meta SET value=? WHERE key='wall'", (json.dumps(d),)); conn.close()
    assert wall_state(c)["mode"] == "overview"


def test_muse_can_set_and_clear_it_with_its_own_token(c):
    r = c.post("/api/update", json={"wall": {"mode": "focus", "thread": "acl", "task": "q1"}}, headers=M); assert r.status_code == 200 and "wall" in r.json()["updated"]
    w = wall_state(c); assert w["set_by"] == "muse" and w["task"] == "q1"
    assert c.post("/api/update", json={"wall": {"mode": "focus", "thread": "nope"}}, headers=M).status_code == 422
    assert wall_state(c)["thread"] == "acl"                                          # the failed update changed nothing
    assert c.post("/api/update", json={"wall": {"mode": "focus"}}, headers=M).status_code == 422
    assert c.post("/api/update", json={"wall": {"mode": "overview"}}, headers=M).status_code == 200
    assert wall_state(c)["mode"] == "overview"


def test_the_change_is_in_the_event_log(c):
    show(c); c.post("/api/action", json={"type": "wall_clear", "section": "threads", "id": "acl"}, headers=Hh)
    conn = db.connect(); kinds = [r["kind"] for r in conn.execute("SELECT kind FROM events WHERE kind LIKE 'wall.%' ORDER BY id")]; conn.close()
    assert kinds == ["wall.set", "wall.clear"]


def test_expiry_is_six_hours_or_the_next_four_am():
    at = lambda h, m=0: datetime(2026, 10, 27, h, m, tzinfo=LOCAL).timestamp()
    hours = lambda a, b: round((b - a) / 3600, 2)
    assert hours(at(9), wall.expiry(at(9))) == 6                                     # morning: +6 h
    assert hours(at(23), wall.expiry(at(23))) == 5                                   # night: 04:00 next day comes first
    assert hours(at(3), wall.expiry(at(3))) == 1                                     # before 04:00: today's 04:00
