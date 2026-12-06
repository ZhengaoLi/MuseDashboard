"""Wall display state: which thread (if any) the wall monitor shows expanded. Presentation only: it changes no task, deadline or focus.

Stored as one row in `meta` (key 'wall'). It expires by itself (TTL or the next 04:00, whichever comes first) and falls back to the overview
when the thread is finished or removed. Set by a human click (server applies it at once) or by Muse (update field `wall`).
"""
import json
from datetime import datetime, timedelta

from .schema import LOCAL

TTL_H = 6
KEY = "wall"


def expiry(now_ts):
    now = datetime.fromtimestamp(now_ts, LOCAL)
    cut = now.replace(hour=4, minute=0, second=0, microsecond=0)
    if cut <= now:
        cut += timedelta(days=1)
    return min(now_ts + TTL_H * 3600, cut.timestamp())


def _iso(ts):
    return datetime.fromtimestamp(ts, LOCAL).isoformat(timespec="seconds")


def store(conn, thread, task, by, now_ts):
    d = {"thread": thread, "task": task, "set_by": by, "set_at": _iso(now_ts), "expires_at": _iso(expiry(now_ts))}
    conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (KEY, json.dumps(d)))
    return d


def drop(conn):
    return conn.execute("DELETE FROM meta WHERE key=?", (KEY,)).rowcount


def view(conn, now_ts):
    """What /api/state shows: {'mode': 'overview'} or {'mode': 'focus', thread, task, set_by, set_at, expires_at}."""
    row = conn.execute("SELECT value FROM meta WHERE key=?", (KEY,)).fetchone()
    if not row:
        return {"mode": "overview"}
    d = json.loads(row["value"])
    if datetime.fromisoformat(d["expires_at"]).timestamp() <= now_ts:
        return {"mode": "overview"}
    t = conn.execute("SELECT data FROM records WHERE section='threads' AND id=?", (d["thread"],)).fetchone()
    t = json.loads(t["data"]) if t else None
    if not t or t.get("status") in ("done", "dropped"):
        return {"mode": "overview"}
    return {"mode": "focus", **d}
