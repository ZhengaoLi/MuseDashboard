"""What the server's compute is doing right now, for the wall: GPU, the jobs holding it, disks, host load. One latest reading, no history, no journal, no events.
Observation only: it never writes to a thread, task or the journal, and it never tells anyone to act. A reading older than STALE_S is shown as stale, never as current."""
import json

from .redact import redact_obj
from .schema import to_ts

API_LEVEL = 2                   # /api/health reports it, so the probe installer knows the backend can take readings
STALE_S = 10 * 60               # the probe runs every minute; ten silent minutes mean "do not trust the numbers"
STALL_IDLE_MIN = 20             # a job holds the GPU but the GPU has done nothing for this long: "possibly stalled" (a hint, not a verdict)
DISK_WARN, DISK_OVER = 85, 90


def store(conn, p, now_iso):
    body = redact_obj(p.model_dump(mode="json"))
    conn.execute("INSERT INTO compute_status(id, received_at, payload) VALUES(1, ?, ?) ON CONFLICT(id) DO UPDATE SET received_at=excluded.received_at, payload=excluded.payload",
                 (now_iso, json.dumps(body, ensure_ascii=False)))
    return {"ok": True, "received_at": now_iso}


def summary(conn, now_ts):
    row = conn.execute("SELECT received_at, payload FROM compute_status WHERE id=1").fetchone()
    if not row:
        return {"status": "never"}
    p = json.loads(row["payload"])
    age = max(0, int(now_ts - to_ts(row["received_at"])))
    jobs = p.get("jobs") or []
    idle = int(p.get("gpu_idle_min") or 0)
    disks = p.get("disks") or []
    return {"status": "ok" if age <= STALE_S else "stale", "age_seconds": age, "measured_at": p.get("measured_at"),
            "gpu": p.get("gpu"), "jobs": jobs, "gpu_idle_min": idle, "host": p.get("host"), "disks": disks,
            "possibly_stalled": bool(jobs) and idle >= STALL_IDLE_MIN,
            "disks_over": [d["mount"] for d in disks if d.get("used_pct", 0) >= DISK_OVER],
            "disks_warn": [d["mount"] for d in disks if DISK_WARN <= d.get("used_pct", 0) < DISK_OVER]}
