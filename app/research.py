"""Research observer storage: what a read-only scan of a research repository found. Observation only.

Three kinds of statement are kept apart and labelled in everything served:
  Observed   a file, a hash, a commit, a ledger row: seen on disk or in git;
  Reported   what an agent wrote in a run log ("completed", "tests pass"): kept as a quotation with its source, never promoted;
  Inferred   left to Muse, never produced here.
Nothing in this module can mark anything as approved by the human, change a thread, a task, a freeze or a next step. The only thing it may open for the human
is an alert when a FROZEN record changed after the last scan or the repository's history was rewritten.
"""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from .redact import redact_obj

KEY = "research_index"
API_LEVEL = 3                                # 3: journal lines carry the thread of files that moved; 2: flag lifecycle, /brief, /baseline, redaction
EPISTEMICS = {"Observed": "files, hashes, git, ledger rows seen by the scanner (read-only)",
              "Reported": "statements agents wrote in run logs; not verified science and not approved by the human",
              "Inferred": "never produced by the observer; Muse must label its own conclusions",
              "User-approved": "recorded only in Muse's own records of the human's decisions; never derived from a log or a result file"}
CHANGE_KEYS = ("new_files", "deleted_files", "changed_files", "new_entries", "edited_entries", "removed_entries", "freeze_changed", "freeze_new", "freeze_deleted", "ledger_growth", "new_commits",
               "new_flags", "activity_without_log")


def _digest(ch):
    core = {k: ch.get(k) for k in CHANGE_KEYS}
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _threads(conn):
    return {r["id"] for r in conn.execute("SELECT id FROM records WHERE section='threads'")}


def _summary(ch, n_exp):
    if ch.get("baseline"):
        return "baseline scan: %d experiments linked (%d log entries, %d files indexed). Observed files and Reported log entries only; no conclusions drawn." % (n_exp, ch.get("new_entries", 0), ch.get("new_sources", 0))
    parts = []
    if isinstance(ch.get("new_entries"), list) and ch["new_entries"]:
        by = {}
        for e in ch["new_entries"]:
            by.setdefault(e["experiment"], []).append(e["title"])
        n = len(ch["new_entries"])
        parts.append("%d new log entr%s (%s)" % (n, "y" if n == 1 else "ies", "; ".join("%s: %s" % (k, ", ".join(t[:50] for t in v[:2])) for k, v in list(by.items())[:3])))
    ed = len(ch.get("edited_entries", [])) + len(ch.get("removed_entries", []))
    if ed:
        parts.append("%d earlier log entr%s edited or removed (history changed)" % (ed, "y" if ed == 1 else "ies"))
    n_res = len(ch.get("changed_files", [])) + len(ch.get("new_files", []))
    if n_res:
        parts.append("%d file(s) new or changed" % n_res)
    if ch.get("deleted_files"):
        parts.append("%d file(s) deleted" % len(ch["deleted_files"]))
    if ch.get("freeze_changed"):
        parts.append("FROZEN record changed: " + ", ".join(ch["freeze_changed"][:3]))
    if ch.get("new_commits"):
        parts.append("%d new commit(s)" % len(ch["new_commits"]))
    if ch.get("activity_without_log"):
        parts.append("files moved with no new log entry in: " + ", ".join(a["experiment"] for a in ch["activity_without_log"][:3]))
    if ch.get("new_flags"):
        parts.append("%d new consistency flag(s)" % len(ch["new_flags"]))
    return "scan: " + "; ".join(parts) + ". Evidence only; open the files before concluding."


def _alert(conn, rid, title, detail, now):
    if conn.execute("SELECT 1 FROM records WHERE section='inbox' AND id=?", (rid,)).fetchone():
        return 0
    data = {"title": title, "kind": "alert", "status": "open", "area": "research", "basis": "observed", "detail": detail}
    conn.execute("INSERT INTO records(section,id,data,created_at,updated_at) VALUES('inbox',?,?,?,?)", (rid, json.dumps(data, ensure_ascii=False), now, now))
    return 1


def _flag_key(exp, f):
    return hashlib.sha1(("%s|%s|%s" % (exp, f.get("code"), "|".join(f.get("evidence", [])[:2]))).encode()).hexdigest()[:16]


def _track_flags(conn, idx, baseline, now):
    """Remember when each flag was first seen. Differences that existed when observation began are `baseline` (known, unconfirmed, never an alert); later ones are `new`; gone ones are resolved."""
    seen = set()
    for e in idx.get("experiments", []):
        for f in e.get("flags", []):
            k = _flag_key(e["id"], f); seen.add(k)
            row = conn.execute("SELECT 1 FROM research_flags WHERE key=?", (k,)).fetchone()
            if row:
                conn.execute("UPDATE research_flags SET last_seen=?, active=1, detail=?, severity=? WHERE key=?", (now, f.get("detail", "")[:300], f.get("severity", "info"), k))
            else:
                conn.execute("INSERT INTO research_flags(key,experiment,code,severity,detail,first_seen,last_seen,origin,active) VALUES(?,?,?,?,?,?,?,?,1)",
                             (k, e["id"], f.get("code"), f.get("severity", "info"), f.get("detail", "")[:300], now, now, "baseline" if baseline else "new"))
    for r in conn.execute("SELECT key FROM research_flags WHERE active=1"):
        if r["key"] not in seen:
            conn.execute("UPDATE research_flags SET active=0, last_seen=? WHERE key=?", (now, r["key"]))


def store_scan(conn, p, now):
    """p: validated ResearchScan. Idempotent: the same change set never produces a second journal entry or a second alert."""
    out = {"ok": True, "stored": True, "journaled": 0, "alerts": 0}
    if not p.ok:
        conn.execute("INSERT INTO research_scans(ts,ok,error,digest,journaled,changes) VALUES(?,?,?,?,0,'{}')", (now, 0, (p.error or "scan failed")[:300], ""))
        return {**out, "ok": False}
    idx, ch = redact_obj(p.index or {}), p.changes or {}
    had_ok = conn.execute("SELECT 1 FROM research_scans WHERE ok=1 LIMIT 1").fetchone()
    baseline = bool(ch.get("baseline")) or not had_ok
    digest = "baseline" if baseline else _digest(ch)
    seen = had_ok if baseline else conn.execute("SELECT 1 FROM research_scans WHERE ok=1 AND digest=? AND journaled=1", (digest,)).fetchone()
    conn.execute("INSERT INTO research_index_store(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (KEY, json.dumps({"scanned_at": p.scanned_at, "stored_at": now, "index": idx, "thread_map": p.thread_map, "stale_hours": p.stale_hours, "verification": p.verification, "duration_s": p.duration_s}, ensure_ascii=False)))
    _track_flags(conn, idx, baseline, now)
    quiet = bool(ch.get("quiet")) and not baseline
    journaled = 0
    if not quiet and not seen:
        known = _threads(conn)
        tmap = {k: v for k, v in (p.thread_map or {}).items() if v in known}
        listed = lambda k: [e for e in (ch.get(k) if isinstance(ch.get(k), list) else []) if isinstance(e, dict)]
        exps = {e.get("experiment") for e in listed("new_entries")} | {e.get("experiment") for e in listed("new_flags")} | {e.get("experiment") for e in listed("activity_without_log")}
        paths = [x for k in ("new_files", "changed_files", "deleted_files") for x in (ch.get(k) if isinstance(ch.get(k), list) else []) if isinstance(x, str)]
        exps |= {k for k in tmap for x in paths if x.startswith(k + "/")}
        threads = {tmap.get(x) for x in exps if x}
        thread = threads.pop() if len(threads) == 1 and None not in threads else None
        conn.execute("INSERT INTO journal(ts,kind,message,title,area,thread) VALUES(?,?,?,?,?,?)",
                     (now, "observed", _summary({**ch, "baseline": baseline, "new_entries": len(idx.get("entries", [])) if baseline else ch.get("new_entries", []), "new_sources": len(idx.get("sources", []))} if baseline else ch, len(idx.get("experiments", []))),
                      "%s observer" % p.source, "research", thread))
        journaled = 1
    alerts = 0
    for path in ch.get("freeze_changed", []):
        new_sha = next((f["sha256"] for f in idx.get("freezes", []) if f["path"] == path), "")
        alerts += _alert(conn, "research-freeze-" + hashlib.sha1((path + new_sha).encode()).hexdigest()[:10], "A frozen research record changed",
                         "%s changed since the last scan (now sha256 %s...). Observed only: whether this is an approved amendment is for you to say." % (path, new_sha[:12]), now)
    if ch.get("git_history_rewritten"):
        alerts += _alert(conn, "research-git-rewrite-" + hashlib.sha1(((idx.get("git") or {}).get("head", "")).encode()).hexdigest()[:10], "The research repository's git history changed non-forward",
                         "The previously seen HEAD is no longer in the recent history. Observed only; progress judgements from commits are paused until you look.", now)
    conn.execute("INSERT INTO research_scans(ts,ok,error,digest,journaled,changes) VALUES(?,1,NULL,?,?,?)",
                 (now, digest, journaled, json.dumps({k: ch.get(k) for k in ("baseline", "quiet") + CHANGE_KEYS}, ensure_ascii=False)[:60000]))
    conn.execute("DELETE FROM research_scans WHERE id NOT IN (SELECT id FROM research_scans ORDER BY id DESC LIMIT 200)")
    out["journaled"], out["alerts"] = journaled, alerts
    return out


def _load(conn):
    r = conn.execute("SELECT value FROM research_index_store WHERE key=?", (KEY,)).fetchone()
    return json.loads(r["value"]) if r else None


def status(conn, now_ts, stale_default=36):
    """The honest freshness of the observer: ok / stale / failed / never. A failed scan keeps the last good index and says so."""
    good = conn.execute("SELECT ts FROM research_scans WHERE ok=1 ORDER BY id DESC LIMIT 1").fetchone()
    last = conn.execute("SELECT ts,ok,error FROM research_scans ORDER BY id DESC LIMIT 1").fetchone()
    if not last:
        return {"status": "never", "last_ok_at": None, "last_scan_at": None, "last_error": None, "age_s": None}
    age = int(now_ts - datetime.fromisoformat(good["ts"].replace("Z", "+00:00")).timestamp()) if good else None
    stale_after = ((_load(conn) or {}).get("stale_hours", stale_default)) * 3600
    st = "failed" if not last["ok"] else "stale" if age is None or age > stale_after else "ok"
    return {"status": st, "last_ok_at": good["ts"] if good else None, "last_scan_at": last["ts"], "last_error": last["error"] if not last["ok"] else None, "age_s": age, "stale_after_h": stale_after // 3600}


def summary(conn, now_ts):
    s = status(conn, now_ts)
    stored = _load(conn)
    if stored:
        exps = stored["index"].get("experiments", [])
        s["experiments"] = len(exps)
        s["review_flags"] = sum(1 for e in exps for f in e.get("flags", []) if f.get("severity") == "review")
    return s


def get(conn, now_ts, experiment=None, entries=False):
    st = status(conn, now_ts)
    stored = _load(conn)
    out = {"ok": True, "observer": st, "epistemics": EPISTEMICS}
    if not stored:
        out["note"] = "no successful scan yet: nothing is known about the research repository"
        return out
    idx = stored["index"]
    exps = idx.get("experiments", [])
    if experiment:
        exps = [e for e in exps if experiment.lower() in e["id"].lower()]
    out["scanned_at"] = stored["scanned_at"]
    out["data_is_stale"] = st["status"] != "ok"
    out["repo"] = {"name": idx.get("repo"), "git": {k: v for k, v in (idx.get("git") or {}).items() if k in ("head", "branch", "dirty", "error")}, "counts": idx.get("counts"),
                   "never_read": "secret-looking file names, environments, caches and data directories"}
    out["verification"] = stored.get("verification")
    out["experiments"] = exps
    if entries and experiment:
        keep = {e["id"] for e in exps}
        out["entries"] = [e for e in idx.get("entries", []) if e["experiment"] in keep]
    life = {r["key"]: r for r in conn.execute("SELECT key,first_seen,origin FROM research_flags WHERE active=1")}
    for e in idx.get("experiments", []):
        for f in e.get("flags", []):
            r = life.get(_flag_key(e["id"], f))
            if r:
                f["first_seen"], f["origin"] = r["first_seen"], "present_at_baseline" if r["origin"] == "baseline" else "new_since_baseline"
    out["review_flags"] = [{"experiment": e["id"], **f} for e in idx.get("experiments", []) for f in e.get("flags", []) if f.get("severity") == "review"][:40]
    tmap = stored.get("thread_map") or {}
    out["unmapped_with_log"] = [e["id"] for e in idx.get("experiments", []) if e["progress_log"]["files"] and e["id"] not in tmap]
    out["recent_changes"] = [{"ts": r["ts"], "ok": bool(r["ok"]), "error": r["error"], "changes": json.loads(r["changes"] or "{}") if r["ok"] else None}
                             for r in conn.execute("SELECT ts,ok,error,changes FROM research_scans ORDER BY id DESC LIMIT 5")]
    return redact_obj(out)


def baseline(conn):
    """The last good index, for the scanner to diff against when its own checkpoint is lost. Research token only."""
    stored = _load(conn)
    return {"ok": True, "index": stored["index"] if stored else None}


def _days_ago(date_s, now_ts):
    try:
        return (now_ts - datetime.fromisoformat(date_s).replace(tzinfo=timezone.utc).timestamp()) / 86400
    except (ValueError, TypeError):
        return None


def brief(conn, now_ts):
    """A small, rule-based digest of where the evidence points, for answering "what have I been doing / what moved / what blocks me / what is the one thing to do".
    It orders EVIDENCE; every item is labelled with its class and its source. It does not say anything is done, approved, or true, and the suggested action is a place to look."""
    st = status(conn, now_ts)
    stored = _load(conn)
    out = {"ok": True, "observer": st, "class": "Inferred (rule-based): orders evidence, asserts no outcome", "data_is_stale": st["status"] != "ok"}
    if not stored:
        out["note"] = "no successful scan yet: nothing is known about the research repository"
        return out
    idx = stored["index"]
    life = {r["key"]: r["origin"] for r in conn.execute("SELECT key,origin FROM research_flags WHERE active=1")}
    by_exp = {}
    for e in idx.get("entries", []):
        by_exp.setdefault(e["experiment"], []).append(e)
    rows = []
    for x in idx.get("experiments", []):
        es = by_exp.get(x["id"], [])
        if not es:
            continue
        last = es[-1]
        res_m = max([r["mtime"] for r in x["results"]["indexed"] if r["kind"] == "result"] + [d["newest_mtime"] for d in x["results"]["dirs"]] + [""])
        dates = [d for d in (last.get("date"), res_m[:10] if res_m else None) if d]
        age = min([a for a in (_days_ago(d, now_ts) for d in dates) if a is not None] or [None]) if dates else None
        if age is None:
            continue
        rows.append((age, x, last, res_m))
    rows.sort(key=lambda r: r[0])
    recent = [r for r in rows if r[0] <= 7][:3]
    out["recent_activity"] = [{"experiment": x["id"], "days_ago": round(age, 1), "last_log_entry": {"date": last.get("date"), "title": last["title"], "markers": last.get("markers", []), "claim": last.get("claim"), "file": last["file"], "line": last.get("line"), "class": "Reported"},
                               "newest_result_file_time": res_m or None,
                               "reported_in_flight": bool(re.search(r"submitted|launched|started|running", last["title"], re.I) and "completed" not in last.get("markers", [])), "jobs": (last.get("jobs") or [])[:4]} for age, x, last, res_m in recent]
    blockers = []
    for age, x, last, _ in recent:
        aw = (x.get("reported_state") or {}).get("awaiting_owner")
        if aw:
            blockers.append({"experiment": x["id"], "kind": "log_says_it_waits_for_the_owner", "entry": aw["entry"], "quote": aw["quote"], "file": aw["file"], "line": aw["line"], "class": "Reported (the log's own words; no later entry records your answer)"})
        for m in ("blocked", "unresolved"):
            if m in last.get("markers", []):
                blockers.append({"experiment": x["id"], "kind": "reported_" + m, "entry": last["title"], "quote": (last.get("marker_lines") or {}).get(m, (last.get("snippet") or [""])[0])[:200], "file": last["file"], "line": last.get("line"),
                                 "class": "Reported (may be resolved since; check the file)"})
    flags = [{"experiment": x["id"], "code": f["code"], "detail": f["detail"], "evidence": f["evidence"][:3],
              "origin": "present_at_baseline" if life.get(_flag_key(x["id"], f)) == "baseline" else "new_since_baseline", "class": "Observed"}
             for x in idx.get("experiments", []) for f in x.get("flags", []) if f.get("severity") == "review"]
    out["observed_inconsistencies"] = flags[:5]
    out["reported_blockers"] = blockers[:3]
    ch = next((json.loads(r["changes"]) for r in conn.execute("SELECT changes FROM research_scans WHERE ok=1 ORDER BY id DESC LIMIT 5") if r["changes"] and not json.loads(r["changes"]).get("quiet") and not json.loads(r["changes"]).get("baseline")), None)
    out["last_change_set"] = {k: (len(v) if isinstance(v, list) else v) for k, v in (ch or {}).items() if v and k not in ("baseline", "quiet")} or None
    action = None
    new_flags = [f for f in flags if f["origin"] == "new_since_baseline"]
    if new_flags:
        f = new_flags[0]
        action = {"rule": "new_review_flag", "text": "Look at %s: %s" % (f["evidence"][0] if f["evidence"] else f["experiment"], f["detail"]), "evidence": f["evidence"]}
    if not action:
        b = next((b for b in blockers if b["kind"] == "log_says_it_waits_for_the_owner"), None)
        if b:
            action = {"rule": "log_waits_for_you", "text": "Open %s (line %s): the log says it is waiting for you (%s)" % (b["file"], b["line"], b["quote"][:90]), "evidence": [b["file"]]}
    if not action:
        for age, x, last, res_m in recent:
            if "completed" in last.get("markers", []) and last.get("claim") in ("all_named_files_present", "some_named_files_not_found_here") and age <= 3:
                named = [r["path"] for r in (last.get("refs") or []) if r.get("status") == "exists" and not r.get("dir") and re.search(r"(table|summary|result|report)", r.get("path", ""), re.I)]
                tabs = sorted([r for r in x["results"]["indexed"] if r["kind"] in ("table", "result")], key=lambda r: r["mtime"], reverse=True)
                path = named[0] if named else (tabs[0]["path"] if tabs and last.get("claim") == "all_named_files_present" else None)
                if path:
                    action = {"rule": "reported_complete_artifact_present", "text": "Open %s: the log reports '%s' and the file exists; I have no record that you have reviewed it" % (path, last["title"][:70]), "evidence": [path, last["file"]]}
                    break
    out["suggested_action"] = action or {"rule": "none", "text": None, "note": "no evidence-based action stands out; do not invent one"}
    out["note"] = "Reported is what an agent wrote, not verified science and not your approval. Say last_ok_at if data_is_stale."
    return redact_obj(out)
