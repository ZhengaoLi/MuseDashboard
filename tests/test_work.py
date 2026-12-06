"""Office hours + computer activity: cleaning rules are plain arithmetic; the API takes aggregates only (no app names, no domains)."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import work
from app.schema import LOCAL

TOKEN, HUMAN, CHRON = "test-token-0123456789abcdef", "human-token-0123456789abcdef", "chronicle-token-0123456789abcdef"
H = 3600
E, X = "geofence_enter", "geofence_exit"


def test_repeated_enters_and_stray_exits_are_ignored():
    ivs = work.office_intervals([(0, X), (1 * H, E), (2 * H, E), (3 * H, E), (8 * H, X), (9 * H, X)], [], 100 * H)
    assert ivs == [(1 * H, 8 * H, False, False)]


def test_a_lost_exit_is_closed_by_the_last_computer_activity():
    spans = [(1 * H, 4 * H), (5 * H, 8 * H)]
    ivs = work.office_intervals([(0, E), (40 * H, X)], spans, 100 * H)
    assert ivs == [(0, 8 * H, True, False)]                                    # estimated, never the 40 h the raw events suggest
    assert work.office_intervals([(0, E), (40 * H, X)], [], 100 * H) == []     # no activity at all: dropped rather than invented


def test_an_enter_after_a_lost_exit_starts_a_new_stay():
    spans = [(1 * H, 6 * H)]
    ivs = work.office_intervals([(0, E), (30 * H, E), (36 * H, X)], spans, 100 * H)
    assert ivs == [(0, 6 * H, True, False), (30 * H, 36 * H, False, False)]


def test_the_open_stay_runs_to_now_and_is_ongoing():
    assert work.office_intervals([(0, E)], [], 5 * H) == [(0, 5 * H, False, True)]
    assert work.office_intervals([(0, E)], [(1 * H, 3 * H)], 30 * H) == [(0, 3 * H, True, False)]       # too old to still be "open"


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", HUMAN)
    monkeypatch.setenv("CHRONICLE_TOKEN", CHRON)
    from app.main import app
    with TestClient(app) as cl:
        yield cl


AUTH = {"Authorization": "Bearer " + CHRON}


def at(day, hh, mm=0):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=LOCAL).isoformat()


def yesterday():
    from app import db
    return db.local_today() - timedelta(days=1)


def day_payload(d, **kw):
    p = {"date": d.isoformat(), "device": "mba15", "first_active": at(d, 9, 10), "last_active": at(d, 21), "active_minutes": 470, "total_samples": 500,
         "categories": {"code": 300, "meeting": 90, "away": 50}, "spans": [[at(d, 9, 10), at(d, 12)], [at(d, 13), at(d, 17)], [at(d, 20), at(d, 21)]]}
    p.update(kw); return p


def post_events(c, d):
    for ev, t in (("arrived_office", at(d, 9)), ("left_office", at(d, 17, 30))):
        assert c.post("/api/context/events", json={"event": ev, "ts": t}, headers=AUTH).json()["stored"]


def test_office_hours_and_activity_inside_the_office(c):
    d = yesterday(); post_events(c, d)
    r = c.post("/api/work/days", json={"days": [day_payload(d)]}, headers=AUTH); assert r.status_code == 200 and r.json()["stored"] == 1
    day = c.get("/api/work", params={"from": d.isoformat(), "to": d.isoformat()}).json()["days"][0]
    assert day["office_minutes"] == 510                                         # 09:00-17:30
    assert day["office_active_minutes"] == 170 + 240                            # 09:10-12:00 and 13:00-17:00; the 20:00 evening block is outside
    assert day["computer_active_minutes"] == 470 and day["categories"]["code"] == 300 and day["devices"] == ["mba15"]
    assert day["estimated"] is False and day["ongoing"] is False


def test_pushing_the_same_day_again_changes_nothing(c):
    d = yesterday(); post_events(c, d)
    for _ in range(2):
        c.post("/api/work/days", json={"days": [day_payload(d)]}, headers=AUTH)
    assert len(c.get("/api/work", params={"from": d.isoformat(), "to": d.isoformat()}).json()["days"]) == 1
    c.post("/api/work/days", json={"days": [day_payload(d, active_minutes=100)]}, headers=AUTH)             # a corrected day replaces the old one
    assert c.get("/api/work", params={"from": d.isoformat(), "to": d.isoformat()}).json()["days"][0]["computer_active_minutes"] == 100


def test_days_without_data_are_null_not_zero(c):
    d = yesterday(); post_events(c, d)
    day = c.get("/api/work", params={"from": d.isoformat(), "to": d.isoformat()}).json()["days"][0]
    assert day["office_minutes"] == 510 and day["computer_active_minutes"] is None and day["categories"] is None
    old = (d - timedelta(days=20)).isoformat()
    assert c.get("/api/work", params={"from": old, "to": old}).json()["days"][0]["office_minutes"] is None   # before any geofence history: unknown


def test_the_state_carries_the_last_seven_days(c):
    w = c.get("/api/state").json()["work"]["days"]
    assert len(w) == 7 and w[-1]["date"] == str(__import__("app.db", fromlist=["x"]).local_today())


def test_only_aggregates_are_accepted(c):
    d = yesterday()
    for bad in ({"top_apps": [{"app": "Mail", "minutes": 3}]}, {"domain": "example.com"}, {"categories": {"Slack": 5}}, {"active_minutes": 2000}, {"date": "2026-13-40"}):
        r = c.post("/api/work/days", json={"days": [day_payload(d, **bad)]}, headers=AUTH)
        assert r.status_code == 422, bad
    assert c.get("/api/work").status_code == 200


def test_auth_and_ranges(c):
    d = yesterday()
    assert c.post("/api/work/days", json={"days": [day_payload(d)]}).status_code == 401
    assert c.post("/api/work/days", json={"days": [day_payload(d)]}, headers={"Authorization": "Bearer " + TOKEN}).status_code == 401      # Muse's token cannot write it
    assert c.get("/api/work", params={"from": "2026-01-01", "to": "2026-12-31"}).status_code == 422
    assert c.get("/api/work", params={"from": "bad"}).status_code == 422
    assert len(c.get("/api/work").json()["days"]) == 14
