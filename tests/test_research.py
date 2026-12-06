"""Research observer storage: auth, idempotent journal, honest freshness, nothing promoted, alerts only for frozen records and rewritten history."""
import json
import time

import pytest
from fastapi.testclient import TestClient

TOKEN, RTOKEN = "test-token-0123456789abcdef", "research-token-0123456789"
M, R = {"Authorization": "Bearer " + TOKEN}, {"Authorization": "Bearer " + RTOKEN}
NOW = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", "human-token-0123456789abcdef")
    monkeypatch.setenv("RESEARCH_TOKEN", RTOKEN)
    from app.main import app
    with TestClient(app) as cl:
        cl.post("/api/update", json={"threads": [{"id": "ev", "title": "Self-evolving", "area": "research", "status": "active"}]}, headers=M)
        yield cl


def index(entries=(), freeze_sha="a" * 64, flags=()):
    return {"repo": "lab", "scanned_at": NOW, "counts": {"files_seen": 5}, "git": {"head": "h1", "branch": "main", "dirty": {"n": 0, "files": []}, "commits": []},
            "experiments": [{"id": "analysis/swb", "dir": "analysis/swb", "progress_log": {"files": [{"path": "analysis/swb/RUN_LOG_SWB.md"}], "entries_n": len(entries), "last_entries": []},
                             "results": {"indexed": [], "dirs": [], "unindexed_n": 0}, "provenance": {"freezes": [], "ledgers": [], "commits": {"n": 0, "latest": []}, "jobs": []},
                             "checks": {"reported": [], "observed": []}, "flags": list(flags)}],
            "entries": [{"key": k, "file": "analysis/swb/RUN_LOG_SWB.md", "experiment": "analysis/swb", "title": k, "date": "2026-11-03", "sha": "s" + k, "markers": [], "snippet": ["x"], "klass": "Reported"} for k in entries],
            "sources": [], "freezes": [{"path": "analysis/swb/FREEZE_SWB.json", "sha256": freeze_sha}], "ledgers": []}


def scan(c, ix, ch, ok=True, tmap=None, headers=R, **kw):
    body = {"source": "lora-project", "ok": ok, "scanned_at": NOW, "index": ix, "changes": ch, "thread_map": tmap or {}, **kw}
    return c.post("/api/research/scan", json=body, headers=headers)


def journal(c):
    return [j for j in c.get("/api/state").json()["journal"] if j.get("title") == "lora-project observer"]


def test_tokens_gate_both_routes(c):
    assert scan(c, index(), {"baseline": True}, headers={}).status_code == 401
    assert scan(c, index(), {"baseline": True}, headers=M).status_code == 401              # the Muse token cannot write observations
    assert c.get("/api/research").status_code == 401
    assert c.get("/api/research", headers=R).status_code == 401                            # the research token cannot read them either
    assert c.get("/api/research", headers=M).status_code == 200


def test_baseline_then_quiet_then_change_is_journaled_once(c):
    assert scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 3}).json()["journaled"] == 1
    assert scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 3}).json()["journaled"] == 0          # a lost checkpoint re-sends a baseline: no duplicate
    quiet = {"baseline": False, "quiet": True}
    assert scan(c, index(["e1"]), quiet).json()["journaled"] == 0
    ch = {"baseline": False, "quiet": False, "new_entries": [{"key": "e2", "file": "f", "experiment": "analysis/swb", "title": "B4 dev done", "date": "2026-11-03"}]}
    assert scan(c, index(["e1", "e2"]), ch, tmap={"analysis/swb": "ev"}).json()["journaled"] == 1
    assert scan(c, index(["e1", "e2"]), ch, tmap={"analysis/swb": "ev"}).json()["journaled"] == 0                           # same change set again
    js = journal(c)
    assert len(js) == 2 and js[0]["kind"] == "observed" and js[0]["thread"] == "ev" and "Evidence only" in js[0]["message"]


def test_unmapped_experiment_never_creates_a_thread(c):
    before = len(c.get("/api/state").json()["threads"])
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1})
    assert len(c.get("/api/state").json()["threads"]) == before
    r = c.get("/api/research", headers=M).json()
    assert r["unmapped_with_log"] == ["analysis/swb"]


def test_failed_scan_keeps_the_last_good_index_and_says_so(c):
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1})
    assert c.get("/api/research", headers=M).json()["observer"]["status"] == "ok"
    r = scan(c, None, None, ok=False, error="repository not accessible")
    assert r.json()["ok"] is False
    g = c.get("/api/research", headers=M).json()
    assert g["observer"]["status"] == "failed" and g["observer"]["last_error"] == "repository not accessible" and g["data_is_stale"] is True
    assert g["experiments"][0]["id"] == "analysis/swb" and g["observer"]["last_ok_at"]          # the earlier good data is still there, labelled
    assert c.get("/api/state").json()["research"]["status"] == "failed"


def test_never_scanned_is_stated_not_assumed(c):
    g = c.get("/api/research", headers=M).json()
    assert g["observer"]["status"] == "never" and "nothing is known" in g["note"]


def test_stale_when_older_than_the_window(c, monkeypatch):
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1}, stale_hours=1)
    import app.db as dbm
    real = time.time
    monkeypatch.setattr(dbm._time, "time", lambda: real() + 3 * 3600)
    assert c.get("/api/research", headers=M).json()["observer"]["status"] == "stale"


def test_frozen_file_change_opens_one_alert_and_only_one(c):
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1})
    ch = {"baseline": False, "quiet": False, "freeze_changed": ["analysis/swb/FREEZE_SWB.json"]}
    assert scan(c, index(["e1"], freeze_sha="b" * 64), ch).json()["alerts"] == 1
    assert scan(c, index(["e1"], freeze_sha="b" * 64), ch).json()["alerts"] == 0
    al = [i for i in c.get("/api/state").json()["inbox"] if i["id"].startswith("research-freeze-")]
    assert len(al) == 1 and al[0]["kind"] == "alert" and al[0]["status"] == "open" and "for you to say" in al[0]["detail"]


def test_the_observer_never_touches_threads_tasks_or_decisions(c):
    c.post("/api/update", json={"queue": [{"id": "t1", "title": "keep", "thread": "ev", "status": "todo"}], "threads": [{"id": "ev", "next_step": "mine"}]}, headers=M)
    snap = lambda: {k: c.get("/api/state").json()[k] for k in ("queue", "threads", "deadlines", "projects", "focus")}
    before = snap()
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1}, tmap={"analysis/swb": "ev"})
    scan(c, index(["e1", "e2"]), {"baseline": False, "quiet": False, "new_entries": [{"key": "e2", "file": "f", "experiment": "analysis/swb", "title": "approved plan", "date": "2026-11-03"}]}, tmap={"analysis/swb": "ev"})
    assert snap() == before


def test_reading_filters_and_returns_entries_with_their_class(c):
    scan(c, index(["e1", "e2"]), {"baseline": True, "new_entries": 2, "new_sources": 1})
    g = c.get("/api/research", params={"experiment": "swb", "entries": "true"}, headers=M).json()
    assert [e["key"] for e in g["entries"]] == ["e1", "e2"] and all(e["klass"] == "Reported" for e in g["entries"])
    assert g["epistemics"]["User-approved"].startswith("recorded only in Muse's own records")
    assert c.get("/api/research", params={"experiment": "nope"}, headers=M).json()["experiments"] == []


def test_bad_payload_is_rejected(c):
    assert c.post("/api/research/scan", json={"ok": True, "scanned_at": NOW, "source": "x"}, headers=R).status_code == 422
    assert c.post("/api/research/scan", json={"ok": True, "scanned_at": NOW, "index": {"experiments": [], "entries": []}, "extra": 1}, headers=R).status_code == 422


# ---- v2: flag lifecycle, brief, baseline recovery, redaction, re-baseline on a schema change

def exp_with(flags=(), entry=None, results=(), dirs=(), awaiting=None):
    ix = index([entry["key"]] if entry else [])
    ix["experiments"][0]["flags"] = list(flags)
    ix["experiments"][0]["reported_state"] = {"awaiting_owner": awaiting, "last_owner_ack": None}
    ix["experiments"][0]["results"] = {"indexed": list(results), "dirs": list(dirs), "unindexed_n": 0}
    if entry:
        ix["entries"] = [entry]
    return ix


FLAG = {"code": "freeze_hash_mismatch", "severity": "review", "detail": "1 file no longer matches", "evidence": ["analysis/swb/a.py", "analysis/swb/FREEZE_SWB.json"]}


def test_differences_present_at_baseline_are_known_not_alerts_and_later_ones_are_new(c):
    r = scan(c, exp_with([FLAG]), {"baseline": True, "new_entries": 0, "new_sources": 0}).json()
    assert r["alerts"] == 0 and r["journaled"] == 1                                         # no flood: one baseline line, no inbox item
    g = c.get("/api/research", headers=M).json()
    assert [f["origin"] for f in g["review_flags"]] == ["present_at_baseline"]
    flag2 = {**FLAG, "code": "log_reports_completion_no_result_artifacts", "evidence": ["analysis/swb/RUN_LOG_SWB.md"]}
    scan(c, exp_with([FLAG, flag2]), {"baseline": False, "quiet": False, "new_flags": [{"experiment": "analysis/swb", "code": flag2["code"], "severity": "review", "detail": "x", "evidence": flag2["evidence"]}]})
    origins = {f["code"]: f["origin"] for f in c.get("/api/research", headers=M).json()["review_flags"]}
    assert origins == {"freeze_hash_mismatch": "present_at_baseline", "log_reports_completion_no_result_artifacts": "new_since_baseline"}
    scan(c, exp_with([flag2]), {"baseline": False, "quiet": False, "new_commits": [{"hash": "x"}]})
    assert [f["code"] for f in c.get("/api/research", headers=M).json()["review_flags"]] == ["log_reports_completion_no_result_artifacts"]      # a resolved flag disappears


def test_a_changed_schema_is_a_rebaseline_not_a_flood():
    import sys, os
    if not os.path.isdir(os.path.join(os.path.dirname(__file__), "..", "ops", "research")):
        pytest.skip("operational tools are not part of the validator's reference copy")
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ops", "research"))
    import scan_repo
    old = {"schema": 1, "sources": [], "entries": [], "freezes": [], "ledgers": [], "experiments": [], "experiment_dirs": []}
    new = {"schema": scan_repo.SCHEMA, "sources": [{"path": "a", "sha256": "1"}], "entries": [], "freezes": [], "ledgers": [], "experiments": [], "experiment_dirs": []}
    d = scan_repo.diff_index(old, new)
    assert d["baseline"] is True and d["reindexed"] is True


def test_baseline_route_serves_the_last_index_to_the_research_token_only(c):
    assert c.get("/api/research/baseline", headers=R).json()["index"] is None
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1})
    assert c.get("/api/research/baseline", headers=R).json()["index"]["entries"][0]["key"] == "e1"
    assert c.get("/api/research/baseline", headers=M).status_code == 401 and c.get("/api/research/baseline").status_code == 401


def test_secrets_in_quoted_log_text_are_never_stored_or_served(c):
    ix = index(["e1"])
    ix["entries"][0]["snippet"] = ["used key sk-abcdefghijklmnopqrstuvwxyz123456 for the run", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789"]
    scan(c, ix, {"baseline": True, "new_entries": 1, "new_sources": 1})
    body = c.get("/api/research", params={"experiment": "swb", "entries": "true"}, headers=M).text
    assert "sk-abcdefghijklmnop" not in body and "abcdefghijklmnopqrstuvwxyz0123456789" not in body and "[redacted]" in body
    stored = c.get("/api/research/baseline", headers=R).text
    assert "sk-abcdefghijklmnop" not in stored


def entry(title, markers, date=None, claim=None, key="k1"):
    d = date or time.strftime("%Y-%m-%d", time.gmtime())
    return {"key": key, "file": "analysis/swb/RUN_LOG_SWB.md", "line": 7, "experiment": "analysis/swb", "title": title, "date": d, "sha": "s" + key, "markers": markers, "claim": claim, "snippet": ["quoted line"], "klass": "Reported"}


def test_brief_orders_evidence_and_offers_at_most_one_place_to_look(c):
    aw = {"entry": "stage ready", "file": "analysis/swb/RUN_LOG_SWB.md", "line": 7, "quote": "Evaluation job NOT submitted: waits for owner review of the cards.", "class": "Reported"}
    scan(c, exp_with([], entry("stage ready", ["approved"]), awaiting=aw), {"baseline": True, "new_entries": 1, "new_sources": 1})
    b = c.get("/api/research/brief", headers=M).json()
    assert b["recent_activity"][0]["experiment"] == "analysis/swb" and b["recent_activity"][0]["last_log_entry"]["class"] == "Reported"
    assert b["suggested_action"]["rule"] == "log_waits_for_you" and "analysis/swb/RUN_LOG_SWB.md" in b["suggested_action"]["text"]
    assert b["reported_blockers"][0]["kind"] == "log_says_it_waits_for_the_owner"
    assert "asserts no outcome" in b["class"]
    assert c.get("/api/research/brief").status_code == 401


def test_brief_never_declares_completion_and_stays_silent_when_nothing_stands_out(c):
    scan(c, exp_with([], entry("tests pass", ["completed", "tests"], claim="all_named_files_present"), results=[{"path": "analysis/swb/results/T.txt", "kind": "table", "mtime": "2026-11-03T10:00:00+00:00"}]),
         {"baseline": True, "new_entries": 1, "new_sources": 1})
    a = c.get("/api/research/brief", headers=M).json()["suggested_action"]
    assert a["rule"] == "reported_complete_artifact_present" and "no record that you have reviewed it" in a["text"] and "approved" not in a["text"].lower()
    scan(c, exp_with([], entry("old note", [], date="2020-01-01")), {"baseline": False, "quiet": False, "new_commits": [{"hash": "y"}]})
    b = c.get("/api/research/brief", headers=M).json()
    assert b["suggested_action"]["rule"] == "none" and b["recent_activity"] == []


def test_a_new_review_flag_outranks_everything_else(c):
    scan(c, exp_with([], entry("x", [])), {"baseline": True, "new_entries": 1, "new_sources": 1})
    scan(c, exp_with([FLAG], entry("x", [])), {"baseline": False, "quiet": False, "new_flags": [{"experiment": "analysis/swb", "code": FLAG["code"], "severity": "review", "detail": "d", "evidence": FLAG["evidence"]}]})
    assert c.get("/api/research/brief", headers=M).json()["suggested_action"]["rule"] == "new_review_flag"


def test_health_reports_the_observer_api_level(c):
    assert c.get("/api/health").json()["research_api"] == 3


def test_a_change_in_a_mapped_experiment_is_tagged_with_its_thread_even_without_a_new_log_entry(c):
    scan(c, index(["e1"]), {"baseline": True, "new_entries": 1, "new_sources": 1}, tmap={"analysis/swb": "ev"})
    ch = {"baseline": False, "quiet": False, "changed_files": ["analysis/swb/results/T.txt"], "activity_without_log": [{"experiment": "analysis/swb", "newest_mtime": "2026-11-03T20:00:00+00:00"}]}
    assert scan(c, index(["e1"]), ch, tmap={"analysis/swb": "ev"}).json()["journaled"] == 1
    assert journal(c)[0]["thread"] == "ev"
