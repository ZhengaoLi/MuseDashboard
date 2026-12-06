"""Office hours and computer activity, per local day. Pure arithmetic over two observations, no model involved:
  * phone geofence events (context_events, place = office), which are noisy: exits get lost, enters repeat;
  * daily aggregates of computer activity pushed by the Chronicle sync (work_days): categories and continuous active spans only.

Office presence is cleaned by fixed rules (see office_intervals); a day that needed a rule is flagged `estimated`, a stay that has not ended is `ongoing`.
"""
import json
from datetime import date, datetime, timedelta

from .schema import LOCAL, WORK_CATEGORIES

MAX_OPEN_S = 14 * 3600                    # a stay with no exit longer than this is closed by the last computer activity instead
MAX_RANGE_DAYS = 62


def _last_active_in(spans, lo, hi):
    """Latest end of any active span that starts inside [lo, hi], clipped to hi; None if there is none."""
    ends = [min(e, hi) for s, e in spans if lo <= s <= hi]
    return max(ends) if ends else None


def office_intervals(events, spans, now):
    """events: [(ts, 'geofence_enter'|'geofence_exit')] oldest first; spans: [(start_ts, end_ts)] of computer activity.
    -> [(start, end, estimated, ongoing)]. Rules:
      * a repeated enter while a stay is open is ignored (iOS repeats);
      * an exit with no open stay is ignored;
      * a stay open longer than MAX_OPEN_S (the exit was lost) is closed at the last computer activity inside its first MAX_OPEN_S, or dropped if there was none;
      * the stay that is still open is `ongoing` and runs up to `now`."""
    out, open_ = [], None

    def close_lost(start):
        end = _last_active_in(spans, start, start + MAX_OPEN_S)
        if end is not None and end > start:
            out.append((start, end, True, False))

    for ts, ty in events:
        if ty == "geofence_enter":
            if open_ is None:
                open_ = ts
            elif ts - open_ > MAX_OPEN_S:                         # the old stay's exit never came; this is a new arrival
                close_lost(open_); open_ = ts
        elif ty == "geofence_exit" and open_ is not None:
            if ts - open_ > MAX_OPEN_S:
                close_lost(open_)
            else:
                out.append((open_, ts, False, False))
            open_ = None
    if open_ is not None:
        if now - open_ <= MAX_OPEN_S:
            out.append((open_, now, False, True))
        else:
            close_lost(open_)
    return out


def _clip_minutes(ivs, lo, hi):
    return sum(max(0.0, min(e, hi) - max(s, lo)) for s, e in ivs) / 60.0


def _merge(ivs):
    ivs = sorted(ivs); out = []
    for s, e in ivs:
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _intersect(a, b):
    i = j = 0; out = []
    while i < len(a) and j < len(b):
        s, e = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if s < e:
            out.append((s, e))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def compute_range(conn, d_from, d_to, now):
    """Per local day in [d_from, d_to] (date objects). Newest day last."""
    if (d_to - d_from).days + 1 > MAX_RANGE_DAYS or d_to < d_from:
        raise ValueError("range must be 1..%d days" % MAX_RANGE_DAYS)
    day_lo = datetime.combine(d_from - timedelta(days=2), datetime.min.time(), tzinfo=LOCAL).timestamp()
    rows = conn.execute("SELECT date,device,data FROM work_days WHERE date>=? AND date<=? ORDER BY date,device",
                        ((d_from - timedelta(days=2)).isoformat(), (d_to + timedelta(days=1)).isoformat())).fetchall()
    per_day, spans = {}, []
    for r in rows:
        d = json.loads(r["data"]); per_day.setdefault(r["date"], []).append((r["device"], d))
        spans += [(_ts(s), _ts(e)) for s, e in d.get("spans", [])]
    spans = _merge(spans)
    ev = [(r["observed_ts"], r["type"]) for r in conn.execute(
        "SELECT type,observed_ts FROM context_events WHERE place='office' AND observed_ts>=? ORDER BY observed_ts", (day_lo,))]
    first = conn.execute("SELECT MIN(observed_ts) m FROM context_events WHERE place='office'").fetchone()["m"]
    ivs = office_intervals(ev, spans, now)
    presence = _merge([(s, e) for s, e, _, _ in ivs])
    days, d = [], d_from
    while d <= d_to:
        lo = datetime.combine(d, datetime.min.time(), tzinfo=LOCAL).timestamp()
        hi = datetime.combine(d + timedelta(days=1), datetime.min.time(), tzinfo=LOCAL).timestamp()
        covered = first is not None and hi > first                    # no geofence history before the first event: unknown, not zero
        mine = [(s, e, est, on) for s, e, est, on in ivs if e > lo and s < hi]
        entries = per_day.get(d.isoformat(), [])
        cats = {k: 0 for k in WORK_CATEGORIES}
        for _, dd in entries:
            for k, v in (dd.get("categories") or {}).items():
                if k in cats:
                    cats[k] += v
        firsts = [dd["first_active"] for _, dd in entries if dd.get("first_active")]
        lasts = [dd["last_active"] for _, dd in entries if dd.get("last_active")]
        day_spans = _merge([(max(s, lo), min(e, hi)) for s, e in spans if e > lo and s < hi])
        days.append({
            "date": d.isoformat(),
            "office_minutes": round(_clip_minutes(presence, lo, hi)) if covered else None,
            "office_active_minutes": round(_clip_minutes(_intersect(day_spans, presence), lo, hi)) if covered and entries else None,
            "computer_active_minutes": sum(dd.get("active_minutes", 0) for _, dd in entries) if entries else None,
            "first_active": min(firsts) if firsts else None, "last_active": max(lasts) if lasts else None,
            "categories": cats if entries else None, "devices": sorted(dv for dv, _ in entries),
            "estimated": any(est for s, e, est, on in mine), "ongoing": any(on for s, e, est, on in mine),
        })
        d += timedelta(days=1)
    return days


def upsert_days(conn, days, now_iso):
    """days: validated WorkDay models. Replaces a (date, device) row as a whole, so a re-run changes nothing."""
    for w in days:
        data = {"first_active": w.first_active, "last_active": w.last_active, "active_minutes": w.active_minutes,
                "total_samples": w.total_samples, "categories": w.categories, "spans": [list(x) for x in w.spans]}
        conn.execute("INSERT INTO work_days(date,device,data,updated_at) VALUES(?,?,?,?) "
                     "ON CONFLICT(date,device) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                     (w.date, w.device, json.dumps(data, separators=(",", ":")), now_iso))
    return len(days)
