"""Research lines: directions inside a thread that open, pause and die. A task joins a line; a pause/kill needs its reason (the pivot record)."""
import pytest
from fastapi.testclient import TestClient

TOKEN = "test-token-0123456789abcdef"
M = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", "human-token-0123456789abcdef")
    from app.main import app
    with TestClient(app) as cl:
        r = cl.post("/api/update", json={"threads": [{"id": "ev", "title": "Self-evolving", "area": "research", "status": "active", "bet": "Skill uptake on 27B"},
                                                    {"id": "ot", "title": "Other", "area": "life", "status": "active"}]}, headers=M)
        assert r.status_code == 200, r.text
        yield cl


def pub(c, body):
    return c.post("/api/update", json=body, headers=M)


def rec(c, sec, rid):
    return next(x for x in c.get("/api/state").json()[sec] if x["id"] == rid)


def test_line_roundtrip_and_bet(c):
    r = pub(c, {"lines": [{"id": "ln-a", "thread": "ev", "title": "27B baseline", "status": "active", "gate": "baseline logs complete", "clarity": "converging"}]})
    assert r.status_code == 200, r.text
    ln = rec(c, "lines", "ln-a")
    assert ln["gate"] == "baseline logs complete" and ln["clarity"] == "converging" and ln["thread"] == "ev"
    assert rec(c, "threads", "ev")["bet"] == "Skill uptake on 27B"


def test_line_needs_a_thread(c):
    r = pub(c, {"lines": [{"id": "ln-x", "title": "no thread"}]})
    assert r.status_code == 422
    r = pub(c, {"lines": [{"id": "ln-x", "thread": "nope", "title": "bad thread"}]})
    assert r.status_code == 422


def test_parked_or_dead_needs_a_reason(c):
    pub(c, {"lines": [{"id": "ln-a", "thread": "ev", "title": "A", "status": "active"}]})
    assert pub(c, {"lines": [{"id": "ln-a", "status": "parked"}]}).status_code == 422
    assert rec(c, "lines", "ln-a")["status"] == "active"
    assert pub(c, {"lines": [{"id": "ln-a", "status": "dead", "why": "ablation showed no effect"}]}).status_code == 200
    assert rec(c, "lines", "ln-a")["why"] == "ablation showed no effect"
    # a reason already on record is enough for a later status-only change
    pub(c, {"lines": [{"id": "ln-a", "status": "parked"}]}); assert rec(c, "lines", "ln-a")["status"] == "parked"


def test_task_line_must_exist_and_share_the_thread(c):
    pub(c, {"lines": [{"id": "ln-a", "thread": "ev", "title": "A", "status": "active"}]})
    assert pub(c, {"queue": [{"id": "t1", "title": "run B0", "thread": "ev", "line": "ln-a"}]}).status_code == 200
    assert rec(c, "queue", "t1")["line"] == "ln-a"
    assert pub(c, {"queue": [{"id": "t2", "title": "x", "thread": "ev", "line": "missing"}]}).status_code == 422
    assert pub(c, {"queue": [{"id": "t3", "title": "x", "thread": "ot", "line": "ln-a"}]}).status_code == 422


def test_cannot_delete_a_line_that_tasks_use(c):
    pub(c, {"lines": [{"id": "ln-a", "thread": "ev", "title": "A", "status": "active"}],
            "queue": [{"id": "t1", "title": "run B0", "thread": "ev", "line": "ln-a"}]})
    assert pub(c, {"lines": [{"id": "ln-a", "delete": True}]}).status_code == 422
    assert pub(c, {"queue": [{"id": "t1", "line": None}]}).status_code in (200, 422)


def test_unknown_field_on_a_line_still_fails_whole_update(c):
    assert pub(c, {"lines": [{"id": "ln-a", "thread": "ev", "title": "A", "progress": 40}]}).status_code == 422
