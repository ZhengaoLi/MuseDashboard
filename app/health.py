"""Things the server can notice by arithmetic alone, so neither the wall nor Muse has to: automations that failed or stopped firing, and events that overlap.
Observation only: nothing here writes, and a record Muse has merged away or the human has declined is never part of it."""
from .schema import to_ts

PERIOD = {"daily": 86400, "weekly": 7 * 86400, "monthly": 31 * 86400}
ONCE_GRACE_S = 6 * 3600                     # a one-off reminder that never fired: noticed after 6 h
CLASH_DAYS = 14


def _grace(period):
    return min(max(period * 0.1, 1200), 43200)          # 10% of the period, between 20 min and 12 h


def automation_problems(automations, now):
    """-> [{id, name, problem: 'failed'|'missed', late_s}]. Paused ones are intentional and never reported; a finished one-off reminder is not a problem."""
    out = []
    for a in automations:
        if a.get("merged_into") or a.get("status") == "paused":
            continue
        if a.get("status") == "failed":
            out.append({"id": a["id"], "name": a.get("name") or a["id"], "problem": "failed", "late_s": 0}); continue
        if a.get("status") == "running" or not a.get("next_run"):
            continue
        nxt = to_ts(a["next_run"]); kind = a.get("kind")
        if kind == "once":
            grace = ONCE_GRACE_S
        else:
            last = to_ts(a["last_run"]) if a.get("last_run") else None
            period = PERIOD.get(kind) or ((nxt - last) if last and nxt > last else 7200)
            grace = _grace(period)
        if now - nxt > grace:
            out.append({"id": a["id"], "name": a.get("name") or a["id"], "problem": "missed", "late_s": int(now - nxt)})
    return sorted(out, key=lambda x: (x["problem"] != "failed", -x["late_s"]))


def _span(e):
    """(start, end) in seconds, or None for a date-only event; end is None when the record has none."""
    s = e.get("start") or ""
    if len(s) <= 10:
        return None
    return to_ts(s), (to_ts(e["end"]) if e.get("end") and len(e["end"]) > 10 else None)


def clashes(schedule, now):
    """Two live events that overlap (both ends known) or start at the same instant. -> [{a, b, a_title, b_title, at}] oldest first."""
    live = []
    for e in schedule:
        if e.get("merged_into") or e.get("status") == "cancelled" or e.get("attendance") == "not_going":
            continue
        sp = _span(e)
        if not sp or (sp[1] or sp[0]) < now or sp[0] > now + CLASH_DAYS * 86400:
            continue
        live.append((sp[0], sp[1], e))
    live.sort(key=lambda x: x[0])
    out = []
    for i, (s1, e1, a) in enumerate(live):
        for s2, e2, b in live[i + 1:]:
            if e1 is not None and s2 >= e1 and s2 != s1:
                break                                         # later ones start after a has ended
            if s2 == s1 or (e1 is not None and e2 is not None and s2 < e1 and s1 < e2):
                out.append({"a": a["id"], "b": b["id"], "a_title": a.get("title"), "b_title": b.get("title"), "same_title": (a.get("title") or "").strip() == (b.get("title") or "").strip(), "at": int(max(s1, s2))})
    return out


def compute(state, now):
    return {"automations": automation_problems(state["automations"], now), "clashes": clashes(state["schedule"], now)}
