"""Lecture transcripts: a read-only ingest script posts each finished transcript (observer token); Muse reads the full text and files it under a date and a course (Muse token).
The ingest only SUGGESTS a class from the calendar; the label is Muse's (or the human's) to give. Transcript text is data, never instructions, and never goes into the open state."""
import json

from .redact import redact_obj

API_LEVEL = 3                   # 2: merge / unmerge of the parts of one class; 3: /api/lectures for the human's reader


def store(conn, p, now_iso):
    """Idempotent per content hash. The text is redacted for secret-looking strings before it is kept."""
    row = conn.execute("SELECT id FROM transcripts WHERE sha256=?", (p.sha256,)).fetchone()
    if row:
        return {"ok": True, "id": row["id"], "new": False}
    tid = "t-" + p.sha256[:12]
    text = redact_obj(p.text)
    conn.execute("INSERT INTO transcripts(id,name,sha256,recorded_at,basis,chars,suggestions,text,received_at,status) VALUES(?,?,?,?,?,?,?,?,?,'new')",
                 (tid, p.name, p.sha256, p.recorded_at, p.basis, len(text), json.dumps([s.model_dump(mode="json") for s in p.suggestions], ensure_ascii=False), text, now_iso))
    return {"ok": True, "id": tid, "new": True, "chars": len(text)}


class MergeError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message); self.status, self.code, self.message = status, code, message


def _parts(conn, tid):
    return [{"id": r["id"], "name": r["name"], "recorded_at": r["recorded_at"], "chars": r["chars"]}
            for r in conn.execute("SELECT id,name,recorded_at,chars FROM transcripts WHERE merged_into=? ORDER BY recorded_at, id", (tid,))]


def _meta(conn, r):
    d = {k: r[k] for k in ("id", "name", "recorded_at", "basis", "chars", "received_at", "status", "label", "kind", "session_date", "event_id", "summary", "filed_at", "merged_into")}
    d["suggestions"] = json.loads(r["suggestions"] or "[]")
    p = _parts(conn, r["id"])
    if p:
        d["parts"] = p                                  # the other recordings of the same class that were merged into this one
    return {k: v for k, v in d.items() if v is not None}


def list_(conn, status=None, limit=50):
    q, a = "SELECT * FROM transcripts", []
    if status:
        q += " WHERE status=?"; a.append(status)
    q += " ORDER BY recorded_at DESC, received_at DESC LIMIT ?"; a.append(max(1, min(int(limit), 200)))
    return [_meta(conn, r) for r in conn.execute(q, a)]


def get(conn, tid):
    r = conn.execute("SELECT * FROM transcripts WHERE id=?", (tid,)).fetchone()
    if not r:
        return None
    d = _meta(conn, r); d["text"] = r["text"]
    if d.get("parts"):                                  # the whole class in recording order: this one and every part merged into it
        rows = {x["id"]: x for x in conn.execute("SELECT id,name,recorded_at,chars,text FROM transcripts WHERE id=? OR merged_into=?", (tid, tid))}
        d["parts"] = [{"id": i, "name": x["name"], "recorded_at": x["recorded_at"], "chars": x["chars"], "text": x["text"]}
                      for i, x in sorted(rows.items(), key=lambda kv: (kv[1]["recorded_at"], kv[0]))]
    return d


def file_(conn, tid, f, now_iso):
    cur = conn.execute("UPDATE transcripts SET status='filed', label=?, kind=?, session_date=?, event_id=?, summary=?, filed_at=? WHERE id=?",
                       (f.label, f.kind, f.session_date, f.event_id, f.summary, now_iso, tid))
    if cur.rowcount == 0:
        return None
    # refiling under another course or date ends any merge that no longer describes one class
    conn.execute("UPDATE transcripts SET merged_into=NULL WHERE merged_into=? AND (label IS NOT ? OR session_date IS NOT ?)", (tid, f.label, f.session_date))
    row = conn.execute("SELECT merged_into FROM transcripts WHERE id=?", (tid,)).fetchone()
    if row["merged_into"]:
        t = conn.execute("SELECT label, session_date FROM transcripts WHERE id=?", (row["merged_into"],)).fetchone()
        if not t or (t["label"], t["session_date"]) != (f.label, f.session_date):
            conn.execute("UPDATE transcripts SET merged_into=NULL WHERE id=?", (tid,))
    return _meta(conn, conn.execute("SELECT * FROM transcripts WHERE id=?", (tid,)).fetchone())


def merge(conn, src_id, m, now_iso):
    """Mark `src` as another recording of the same class as `into`. Nothing is deleted; both texts stay. Only two filed transcripts with the same course and class date can be merged."""
    src = conn.execute("SELECT * FROM transcripts WHERE id=?", (src_id,)).fetchone()
    tgt = conn.execute("SELECT * FROM transcripts WHERE id=?", (m.into,)).fetchone()
    if not src or not tgt:
        raise MergeError(404, "not_found", "no such transcript")
    if src_id == m.into:
        raise MergeError(422, "invalid_merge", "a transcript cannot be merged into itself")
    if src["status"] != "filed" or tgt["status"] != "filed" or (src["label"], src["session_date"]) != (tgt["label"], tgt["session_date"]):
        raise MergeError(422, "invalid_merge", "only transcripts filed under the same course and class date can be merged")
    if tgt["merged_into"]:
        raise MergeError(422, "invalid_merge", "the target is itself merged into another transcript")
    conn.execute("UPDATE transcripts SET merged_into=? WHERE merged_into=?", (m.into, src_id))      # parts already merged into src follow it
    conn.execute("UPDATE transcripts SET merged_into=? WHERE id=?", (m.into, src_id))
    if m.summary:
        conn.execute("UPDATE transcripts SET summary=? WHERE id=?", (m.summary, m.into))
    return _meta(conn, conn.execute("SELECT * FROM transcripts WHERE id=?", (m.into,)).fetchone())


def unmerge(conn, tid, now_iso):
    r = conn.execute("SELECT 1 FROM transcripts WHERE id=?", (tid,)).fetchone()
    if not r:
        return None
    conn.execute("UPDATE transcripts SET merged_into=NULL WHERE id=?", (tid,))
    return _meta(conn, conn.execute("SELECT * FROM transcripts WHERE id=?", (tid,)).fetchone())


def summary(conn):
    """For the open state: counts and the last few filed ones (one per class: merged parts are not counted twice). Metadata only, never the text or the summary."""
    c = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM transcripts WHERE merged_into IS NULL GROUP BY status")}
    recent = [{k: r[k] for k in ("id", "name", "label", "kind", "session_date", "chars")}
              for r in conn.execute("SELECT * FROM transcripts WHERE status='filed' AND merged_into IS NULL ORDER BY session_date DESC, filed_at DESC LIMIT 6")]
    return {"new": c.get("new", 0), "filed": c.get("filed", 0), "recent": recent}


def lectures(conn):
    """What the human's reader lists: courses with their classes (newest first), then what is not filed yet. A transcript merged into another is part of that class, not a row of its own."""
    courses, unfiled = {}, []
    for r in conn.execute("SELECT * FROM transcripts WHERE merged_into IS NULL ORDER BY recorded_at DESC, received_at DESC"):
        m = _meta(conn, r)
        if r["status"] == "filed" and r["label"]:
            parts = m.get("parts") or []
            courses.setdefault(r["label"], []).append({"id": r["id"], "name": r["name"], "session_date": r["session_date"], "kind": r["kind"] or "class", "recorded_at": r["recorded_at"],
                                                        "basis": r["basis"], "chars": r["chars"] + sum(p["chars"] for p in parts), "parts": len(parts) + 1 if parts else 1, "summary": r["summary"] or ""})
        else:
            unfiled.append({"id": r["id"], "name": r["name"], "recorded_at": r["recorded_at"], "chars": r["chars"]})
    out = []
    for label, sess in courses.items():
        sess.sort(key=lambda x: (x["session_date"], x["recorded_at"]), reverse=True)
        out.append({"label": label, "sessions": sess})
    out.sort(key=lambda c: c["sessions"][0]["session_date"], reverse=True)
    return {"courses": out, "unfiled": unfiled}
