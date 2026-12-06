"""Compute reading for the wall: observer token only, one overwritten row, honest freshness, no journal, no events, redacted labels, bounded sizes."""
import time

import pytest
from fastapi.testclient import TestClient

TOKEN, RTOKEN = "test-token-0123456789abcdef", "research-token-0123456789"
M, R = {"Authorization": "Bearer " + TOKEN}, {"Authorization": "Bearer " + RTOKEN}


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", "human-token-0123456789abcdef")
    monkeypatch.setenv("RESEARCH_TOKEN", RTOKEN)
    from app.main import app
    with TestClient(app) as cl:
        yield cl


def reading(**kw):
    r = {"measured_at": now(), "gpu": {"name": "RTX 5060 Ti", "util_pct": 71, "mem_used_mb": 11200, "mem_total_mb": 16311, "temp_c": 54, "power_w": 118.5},
         "jobs": [{"name": "python", "label": "analysis/sw_baseline_eval", "gpu_mem_mb": 10900, "running_min": 192}], "gpu_idle_min": 0,
         "disks": [{"mount": "/", "used_pct": 77, "free_gb": 213}, {"mount": "/data", "used_pct": 51, "free_gb": 429}],
         "host": {"load1": 3.2, "cpus": 16, "mem_avail_gb": 24.5}}
    r.update(kw)
    return r


def post(c, body, headers=R):
    return c.post("/api/compute", json=body, headers=headers)


def state(c):
    return c.get("/api/state").json()


def test_never_before_first_reading(c):
    assert state(c)["compute"] == {"status": "never"}


def test_auth(c):
    assert c.post("/api/compute", json=reading()).status_code == 401
    assert post(c, reading(), {"Authorization": "Bearer nope-nope-nope-nope"}).status_code == 401
    assert post(c, reading(), M).status_code == 401               # the Muse token must not write server readings
    assert state(c)["compute"]["status"] == "never"


def test_disabled_without_token(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db")); monkeypatch.setenv("MUSE_TOKEN", TOKEN); monkeypatch.delenv("RESEARCH_TOKEN", raising=False)
    from app.main import app
    with TestClient(app) as cl:
        assert cl.post("/api/compute", json=reading(), headers=R).status_code == 503


def test_reading_shows_in_state(c):
    r = post(c, reading()); assert r.status_code == 200 and r.json()["ok"] is True
    s = state(c)["compute"]
    assert s["status"] == "ok" and s["age_seconds"] < 30
    assert s["gpu"]["util_pct"] == 71 and s["gpu"]["mem_total_mb"] == 16311
    assert s["jobs"][0]["label"] == "analysis/sw_baseline_eval" and s["host"]["cpus"] == 16
    assert [d["mount"] for d in s["disks"]] == ["/", "/data"]
    assert s["possibly_stalled"] is False and s["disks_over"] == [] and s["disks_warn"] == []


def test_overwrites_one_row_and_writes_nothing_else(c):
    before = state(c); post(c, reading()); post(c, reading(gpu_idle_min=3, jobs=[]))
    after = state(c)
    assert after["compute"]["jobs"] == [] and after["compute"]["gpu_idle_min"] == 3
    assert after["journal_total"] == before["journal_total"]      # no journal line, no event, no alert
    assert after["inbox"] == before["inbox"]


def test_possibly_stalled_needs_a_job_and_a_long_idle(c):
    post(c, reading(gpu_idle_min=25)); assert state(c)["compute"]["possibly_stalled"] is True
    post(c, reading(gpu_idle_min=19)); assert state(c)["compute"]["possibly_stalled"] is False
    post(c, reading(gpu_idle_min=500, jobs=[])); assert state(c)["compute"]["possibly_stalled"] is False   # an idle GPU with no job is just idle


def test_disk_levels(c):
    post(c, reading(disks=[{"mount": "/", "used_pct": 90, "free_gb": 90}, {"mount": "/data", "used_pct": 85, "free_gb": 100}, {"mount": "/x", "used_pct": 84, "free_gb": 1}]))
    s = state(c)["compute"]
    assert s["disks_over"] == ["/"] and s["disks_warn"] == ["/data"]


def test_stale_is_not_presented_as_current(c, monkeypatch):
    from app import db
    old = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 3600))
    with monkeypatch.context() as m:
        m.setattr(db, "now_iso", lambda: old)
        post(c, reading())
    s = state(c)["compute"]
    assert s["status"] == "stale" and s["age_seconds"] >= 3500


def test_validation(c):
    assert post(c, dict(reading(), surprise=1)).status_code == 422                       # extra=forbid
    assert post(c, reading(gpu={"name": "x", "util_pct": 101, "mem_used_mb": 1, "mem_total_mb": 2})).status_code == 422
    assert post(c, reading(jobs=[{"name": "python"}] * 9)).status_code == 422
    assert post(c, reading(disks=[{"mount": "/", "used_pct": 1, "free_gb": 1}] * 5)).status_code == 422
    assert post(c, {"gpu": None}).status_code == 422                                      # measured_at is required
    assert c.post("/api/compute", content=b"x" * (65 * 1024), headers=dict(R, **{"Content-Type": "application/json"})).status_code == 413
    assert state(c)["compute"]["status"] == "never"


def test_secret_looking_label_is_redacted(c):
    post(c, reading(jobs=[{"name": "python", "label": "run --api-key=sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "gpu_mem_mb": 1, "running_min": 1}]))
    assert "sk-ant-api03-AAAA" not in str(state(c)["compute"])


def test_health_tells_the_probe_installer_the_backend_can_take_readings(c):
    h = c.get("/api/health").json()
    assert h["compute_api"] >= 1 and h["status"] == "ok"


def test_host_cpu_and_memory_fields(c):
    h = {"load1": 3.2, "cpus": 16, "mem_avail_gb": 24.5, "mem_total_gb": 31.3, "cpu_pct": 23}
    assert post(c, reading(host=h)).status_code == 200
    assert state(c)["compute"]["host"] == h
    old = {"load1": 3.2, "cpus": 16, "mem_avail_gb": 24.5}                                 # a probe that predates the two fields still works
    assert post(c, reading(host=old)).status_code == 200 and state(c)["compute"]["host"].get("cpu_pct") is None
    assert post(c, reading(host=dict(h, cpu_pct=101))).status_code == 422
    assert post(c, reading(host=dict(h, cpu_pct=-1))).status_code == 422
    assert post(c, reading(host=dict(h, mem_total_gb=-5))).status_code == 422
