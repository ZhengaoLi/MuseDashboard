"""Frontend validation (runs inside the sandboxed validator container).
validate: seeds a throwaway server and tests rendering, interaction and safety; smoke: GET-only check of a live server."""
import argparse, json, os, re, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from playwright.sync_api import sync_playwright

VIEWS = {"home": ["focus", "needs-you", "upcoming", "in-progress", "matters"], "week": ["week-grid"], "timeline": ["timeline-full"], "papers": ["papers"], "log": ["log"], "system": ["routines", "system-status"]}
OPTIONAL = {"needs-you", "upcoming", "in-progress"}          # hidden (not empty placeholders) when they have nothing to show
ALL_SECTIONS = [s for v in VIEWS.values() for s in v]
VIEWPORTS = {"desktop": (1280, 800), "mobile": (390, 844)}
RAW_ENUM = re.compile(r"\b(TODO|UNKNOWN|OBSERVED|PLANNED|UNCONFIRMED|IN_PROGRESS)\b")
LIMITS = {"needs-you": ("inbox", 5), "in-progress": ("queue", 6)}
checks = []


def rec(name, ok, detail=""):
    checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]})


def call(base, path, method="GET", body=None, token=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read())
        except Exception: return e.code, None


def wait_up(base):
    for _ in range(60):
        try:
            if call(base, "/api/health")[0] == 200: return True
        except Exception: pass
        time.sleep(0.5)
    return False


def iso(days=0, hours=0, minutes=0):
    return (datetime.now(timezone.utc) + timedelta(days=days, hours=hours, minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def dst_days(year):
    """Real US DST transitions for America/New_York, read from the tz database (never hard-coded)."""
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York"); out = []; d = datetime(year, 1, 1, 12, tzinfo=ny); prev = d.utcoffset()
    while d.year == year:
        d += timedelta(days=1)
        if d.utcoffset() != prev: out.append(d.date()); prev = d.utcoffset()
    return out


def next_dst(kind):
    """Next transition (kind 'start' = March, 'end' = November) that is at least 40 days away."""
    horizon = (datetime.now(timezone.utc) + timedelta(days=40)).date()
    for y in range(datetime.now().year, datetime.now().year + 4):
        for d in dst_days(y):
            if d > horizon and ((kind == "start" and d.month == 3) or (kind == "end" and d.month == 11)): return d.isoformat()
    raise RuntimeError("no DST transition found")


def fixture(today):
    th = [{"id": "fxid-th-%d" % i, "title": "Fixture thread %d" % i, "area": a, "template": t, "status": s}
          for i, (a, t, s) in enumerate([("research", "paper", "active"), ("course", "course", "active"), ("purchase", "purchase", "active"),
                                         ("health", "cycle", "active"), ("life", "event", "paused"), ("system", "generic", "active"), ("career", "application", "done"), ("career", "application", "done")], 1)]
    th[0].update(stages=["Write", "Submit", "Review"], stage="Write", summary="Thread one summary")
    th[2].update(stages=["Look", "Buy"], stage="Look", ui_actions=[
        {"id": "fx_book", "label": "Fixture book it", "intent": "schedule_fixture",
         "steps": [{"id": "slot", "prompt": "Fixture when?", "choices": [{"value": "am", "label": "Fixture morning"}, {"value": "pm", "label": "Fixture afternoon"}]}]},
        {"id": "fx_nudge", "label": "Fixture nudge me", "intent": "nudge_fixture"},
        {"id": "fx_danger", "label": "Fixture risky ask", "intent": "risky_fixture", "sensitive": True}])
    th[2]["next_step"] = "Fixture next step"
    th[0]["ui_actions"] = [{"id": "fx_old", "label": "Fixture expired action", "intent": "old_fixture", "expires_at": "2001-01-01"}]
    f = {"focus": {"title": '<img src=x onerror="window.__xss=1"> Fixture focus', "task": "fxid-q-rec", "project": "fxid-th-3", "reason": "Fixture reason <script>window.__xss=2</script>", "priority": "p1", "basis": "recommended"},
         "threads": th,
         "inbox": [{"id": "fxid-in-1", "title": "Fixture sensitive confirm", "kind": "confirm", "sensitive": True, "status": "open", "detail": "sensitive detail"},
                   {"id": "fxid-in-2", "title": "Fixture decision pick", "kind": "decision", "options": ["Option A", "Option B"], "status": "open"},
                   {"id": "fxid-in-3", "title": "Fixture alert ack", "kind": "alert", "status": "open"},
                   {"id": "fxid-in-4", "title": "Fixture todo ask", "kind": "todo", "status": "open"}],
         "queue": [{"id": "fxid-q-%d" % i, "title": "Fixture queue item %d" % i, "status": ["active", "active", "blocked", "waiting", "todo", "active", "done", "active", "active", "active"][(i - 1) % 10],
                    "order": i, "priority": "p1" if i < 3 else None, "thread": "fxid-th-%d" % (1 + i % 3),
                    "note": "Supporting note %d. Second sentence that is rather long to test wrapping on narrow screens." % i} for i in range(1, 13)],
         "deadlines": [{"id": "fxid-d-%d" % i, "title": "Fixture deadline %d" % i, "due": iso(days=i - 2), "status": "open", "thread": "fxid-th-2", "note": "d note"} for i in range(1, 7)]
                      + [{"id": "fxid-d-shared", "title": "Fixture shared deadline", "due": iso(days=3, hours=1), "thread": "fxid-th-3"}],
         "schedule": [{"id": "fxid-s-%d" % i, "title": "Fixture event %d" % i, "start": iso(days=i), "location": "Room %d" % i, "status": ["confirmed", "unconfirmed"][i % 2]} for i in range(1, 6)]
                     + [{"id": "fxid-s-shared", "title": "Fixture shared event", "start": iso(days=3, hours=1), "status": "unconfirmed", "thread": "fxid-th-3"}],
         "automations": [{"id": "fxid-a-%d" % i, "name": "Fixture routine %d" % i, "frequency": "daily", "kind": "daily", "next_run": iso(hours=i * 3), "status": "ok"} for i in range(1, 5)]
                        + [{"id": "fxid-a-w", "name": "Fixture weekly job", "kind": "weekly", "next_run": iso(days=2)}, {"id": "fxid-a-always", "name": "Fixture always job", "kind": "always"},
                           {"id": "fxid-a-once", "name": "Fixture once reminder", "kind": "once", "next_run": iso(days=3, hours=-4), "thread": "fxid-th-3"}],
         "journal": [{"message": "Fixture digest %d. Details follow here for the day." % i, "kind": "digest"} for i in range(1, 15)]
                    + [{"message": "Fixture decision text. Because reasons.", "kind": "decision"}, {"message": "Fixture alert text.", "kind": "alert"}, {"message": "Fixture plain note.", "kind": "note"}]}
    ty = (datetime.fromisoformat(today) - timedelta(days=1)).strftime("%Y-%m-%d")
    tm = (datetime.fromisoformat(today) + timedelta(days=1)).strftime("%Y-%m-%d")
    f["queue"] += [
        {"id": "fxid-q-p1", "title": "Fixture plan tonight todo", "status": "todo", "priority": "p3", "planned_for": today, "time_hint": "tonight"},
        {"id": "fxid-q-p2", "title": "Fixture plan morning active", "status": "active", "planned_for": today, "time_hint": "morning", "order": 1, "thread": "fxid-th-3"},
        {"id": "fxid-q-p3", "title": "Fixture plan tomorrow", "status": "todo", "planned_for": tm, "time_hint": "evening"},
        {"id": "fxid-q-p4", "title": "Fixture plan missed", "status": "todo", "planned_for": ty},
        {"id": "fxid-q-p5", "title": "Fixture plan done", "status": "done", "planned_for": today},
        {"id": "fxid-q-p6", "title": "Fixture high priority unplanned", "status": "todo", "priority": "p0"},
        {"id": "fxid-q-arch", "title": "Fixture archived open task", "status": "waiting", "thread": "fxid-th-7"},
        {"id": "fxid-q-arch2", "title": "Fixture archived active task", "status": "active", "thread": "fxid-th-8"},
        {"id": "fxid-q-rec", "title": "Fixture recommended work", "status": "active", "thread": "fxid-th-3", "order": 0, "priority": "p0"},
        {"id": "fxid-q-recdup", "title": "Fixture recommended work copy", "status": "active", "thread": "fxid-th-1", "order": 0, "priority": "p0"}]
    f["inbox"] += [{"id": "fxid-in-ns", "title": "Fixture long ask without status", "kind": "decision",
                    "options": ["Fixture long option text that has to wrap on a phone screen", "Fixture short option"],
                    "detail": "Fixture sentence one is short. " + "Filler words that make the explanation long enough to need folding. " * 8 + "END-MARK-NEEDS"}]
    f["inbox"][-1].pop("status", None)
    f["threads"] += [{"id": "zz-fixture-hidden", "title": "Fixture hidden test thread", "area": "life", "status": "active"},
                     {"id": "fxid-th-9", "title": "Fixture long summary thread", "area": "life", "status": "active",
                      "summary": "Fixture intro sentence for a long plan.\n\n" + "\n\n".join("Fixture day %d: South | %s. McMahon | %s." % (i, "lorem ipsum dolor sit amet " * 4, "consectetur adipiscing elit " * 4) for i in range(1, 6)) + "\n\nFIXTURE-END-MARK"}]
    f["threads"][5]["stage"] = "unknown"
    f["deadlines"] += [{"id": "fxid-d-soon", "title": "Fixture formal deadline soon", "due": iso(days=5), "status": "open", "thread": "fxid-th-2"}]
    f["schedule"] += [{"id": "fxid-s-habit%d" % i, "title": "Fixture daily habit", "start": iso(days=i, hours=1), "status": "confirmed"} for i in range(1, 6)]
    yd = (datetime.fromisoformat(today) - timedelta(days=1)).strftime("%Y-%m-%d"); d3 = (datetime.fromisoformat(today) - timedelta(days=3)).strftime("%Y-%m-%d")
    qs = "Fixture quote sentence really is in the abstract."
    def pap(n, day, rank, **kw):
        d = {"id": "fxp%d" % n, "kind": "paper", "title": "Fixture paper %d about balancing adapters across tasks" % n, "arxiv_id": "2610.%05d" % (700 + n), "rec_date": day, "rank": rank,
             "authors": ["Fixture Author %d" % k for k in range(1, 5)], "published": day, "abstract": "Fixture abstract for paper %d. %s Another sentence follows here." % (n, qs),
             "reason": "Fixture reason %d: matches the fixture thread." % n, "projects": ["fxid-th-1", "no-such-project"],
             "sources": [{"name": "arxiv", "url": "https://arxiv.org/abs/2610.%05d" % (700 + n)}, {"name": "huggingface", "url": "https://huggingface.co/papers/2610.%05d" % (700 + n)}]}
        d.update(kw); return d
    f["papers"] = [pap(1, today, 1, quote=qs, reason='<img src=x onerror="window.__xss=3"> Fixture hostile reason', sources=[{"name": "arxiv", "url": "https://arxiv.org/abs/2610.00701"}, {"name": "huggingface", "url": "https://huggingface.co/papers/2610.00701"}, {"name": "scholar", "url": "https://scholar.google.com/scholar?q=fixture"}]),
                   pap(2, today, 2, quote="This quote is not in the abstract."), pap(3, today, 3, title="Fixture paper 3 " + "with a very long title that must wrap on a narrow phone screen " * 3),
                   pap(4, today, 4), pap(5, today, 5), pap(6, yd, 1), pap(7, yd, 2),
                   {"id": "dm", "kind": "day", "rec_date": d3, "title": "No recommendation", "candidates": 48, "note": "Fixture empty day: nothing matched closely."}]
    f["schedule"] += [
        {"id": "fxid-s-neg", "title": "Fixture neg event", "start": iso(minutes=20), "status": "confirmed", "thread": "fxid-th-3"},
        {"id": "fxid-s-tz1", "title": "Fixture tz offset EDT", "start": "2030-10-19T08:30:00-04:00", "status": "confirmed"},
        {"id": "fxid-s-tz2", "title": "Fixture tz naive EDT", "start": "2030-10-19T14:30", "status": "confirmed"},
        {"id": "fxid-s-tz3", "title": "Fixture tz offset EST", "start": "2030-11-04T10:00:00-05:00", "status": "confirmed"},
        {"id": "fxid-s-tz4", "title": "Fixture tz naive EST", "start": "2030-11-04T10:00", "status": "confirmed"},
        {"id": "fxid-s-dst1", "title": "Fixture dst end naive", "start": next_dst("end") + "T09:00", "status": "confirmed"},
        {"id": "fxid-s-dst2", "title": "Fixture dst end offset ok", "start": next_dst("end") + "T09:00:00-05:00", "status": "confirmed"},
        {"id": "fxid-s-dst3", "title": "Fixture dst end slip", "start": next_dst("end") + "T09:00:00-04:00", "status": "confirmed"},
        {"id": "fxid-s-dstlate", "title": "Fixture dst end late", "start": next_dst("end") + "T23:30", "status": "confirmed"},
        {"id": "fxid-s-dstutc", "title": "Fixture dst end utc", "start": next_dst("end") + "T03:30:00Z", "status": "confirmed"},
        {"id": "fxid-s-dst4", "title": "Fixture dst start naive", "start": next_dst("start") + "T10:00", "status": "confirmed"},
        {"id": "fxid-s-dst5", "title": "Fixture dst start offset ok", "start": next_dst("start") + "T10:00:00-04:00", "status": "confirmed"},
        {"id": "fxid-s-dst6", "title": "Fixture dst start slip", "start": next_dst("start") + "T10:00:00-05:00", "status": "confirmed"}]
    f["automations"] += [{"id": "fxid-a-solo", "name": "Fixture solo reminder", "kind": "once", "next_run": iso(minutes=40)}]
    f["deadlines"] += [{"id": "fxid-d-aoe", "title": "Fixture AoE deadline", "due": "2030-10-22T07:59:00-04:00"}]
    return f


def open_page(browser, vp, base, token=None, posts=None):
    w, h = VIEWPORTS[vp]
    ctx = browser.new_context(viewport={"width": w, "height": h}, service_workers="block")
    if token: ctx.add_init_script("try{localStorage.setItem('muse-human-token','%s')}catch(e){}" % token)
    pg = ctx.new_page()
    st = {"errors": [], "dialogs": [], "bad_requests": []}
    origin = re.match(r"https?://[^/]+", base).group(0)
    def route(r):
        req = r.request
        ok = req.url.startswith(origin) and (req.method == "GET" or (req.method == "POST" and req.url == origin + "/api/action"))
        if req.method == "POST" and req.url == origin + "/api/action" and posts is not None: posts.append(req.post_data)
        if not ok: st["bad_requests"].append("%s %s" % (req.method, req.url)); r.abort()
        else: r.continue_()
    pg.route("**/*", route)
    pg.on("console", lambda m: st["errors"].append("console.%s: %s" % (m.type, m.text)) if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: st["errors"].append("pageerror: %s" % e))
    pg.on("requestfailed", lambda r: st["errors"].append("requestfailed: %s" % r.url) if r.url.startswith(origin) else None)
    pg.on("dialog", lambda d: (st["dialogs"].append(d.message), d.dismiss()))
    pg.goto(base + "/", wait_until="load")
    pg.wait_for_timeout(1200)
    return ctx, pg, st


def go(pg, view):
    pg.evaluate("location.hash='#%s'" % view); pg.wait_for_timeout(350)


JS_STATS = """(secs) => {
  const out = {sections: {}};
  for (const id of secs) {
    const e = document.getElementById(id);
    out.sections[id] = e ? {text: e.innerText.trim(), visible: !!(e.offsetWidth && e.offsetHeight), top: e.getBoundingClientRect().top,
       heading: (e.querySelector('h1,h2,h3') || {}).innerText || ''} : null;
  }
  out.overflow = document.documentElement.scrollWidth > document.documentElement.clientWidth + 1;
  const root = '#muse-actions-root';
  out.forbidden = [...document.querySelectorAll('form,input,textarea,select,iframe,object,embed,[contenteditable]')].filter(e => !e.closest(root)).length;
  out.badButtons = [...document.querySelectorAll('button')].filter(b => !b.closest(root) && !b.hasAttribute('data-act') && !b.hasAttribute('data-ui') && b.id !== 'theme-toggle').length;
  out.extlinks = [...document.querySelectorAll('a[href]')].filter(a => !a.href.startsWith(location.origin) && !a.closest('#papers')).length;      // only the Papers page may link out (checked separately)
  out.body = document.body.innerText;
  let min = 99; const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const n = w.currentNode; if (!n.textContent.trim()) continue; const el = n.parentElement; if (el.closest('[hidden]')) continue;
    const cs = getComputedStyle(el); if (cs.display === 'none' || cs.visibility === 'hidden') continue; const fs = parseFloat(cs.fontSize); if (fs < min) min = fs; }
  out.minFont = min;
  out.xss = window.__xss || null; out.injected = document.querySelectorAll('img[src="x"], script:not([src])').length;
  out.hasActions = typeof window.MuseActions === 'object';
  out.tlRows = document.querySelectorAll('#upcoming .tl').length;
  return out; }"""


def assess(vp, pg, st, label, view, fx=None, outdir=None):
    secs = VIEWS[view]
    go(pg, view)
    s = pg.evaluate(JS_STATS, ALL_SECTIONS)
    tag = "%s/%s/%s" % (label, vp, view)
    missing = [i for i in secs if s["sections"][i] is None]
    rec("%s: sections present (#%s)" % (tag, ",#".join(secs)), not missing, "missing %s" % missing)
    blank = [i for i in secs if s["sections"][i] and not (i in OPTIONAL and not fx) and (not s["sections"][i]["visible"] or len(s["sections"][i]["text"]) < 2)]
    rec("%s: sections visible and non-blank" % tag, not blank, "blank/hidden %s" % blank)
    nohead = [i for i in secs if s["sections"][i] and not s["sections"][i]["heading"].strip()]
    rec("%s: sections have headings" % tag, not nohead, nohead)
    rec("%s: no JS/console errors, failed requests or dialogs" % tag, not (st["errors"] or st["dialogs"]), "; ".join(st["errors"] + st["dialogs"]))
    rec("%s: only same-origin GET (and /api/action POST) requests" % tag, not st["bad_requests"], "; ".join(st["bad_requests"]))
    rec("%s: no horizontal scrolling" % tag, not s["overflow"])
    rec("%s: no typing controls; every button is data-act/data-ui/theme toggle; no off-site links" % tag, s["forbidden"] == 0 and s["badButtons"] == 0 and s["extlinks"] == 0,
        "controls=%s buttons=%s extlinks=%s" % (s["forbidden"], s["badButtons"], s["extlinks"]))
    rec("%s: text >= 11px" % tag, s["minFont"] >= 11, "min %.1fpx" % s["minFont"])
    rec("%s: nothing injected/executed from data (XSS)" % tag, s["xss"] is None and s["injected"] == 0, "xss=%s injected=%s" % (s["xss"], s["injected"]))
    rec("%s: protected interaction layer loaded" % tag, s["hasActions"])
    pg.screenshot(path=os.path.join(outdir, "%s-%s-%s-fold.png" % (label, vp, view)))
    if view == "home": pg.screenshot(path=os.path.join(outdir, "%s-%s-%s-full.png" % (label, vp, view)), full_page=True)
    if view == "home" and not fx and label == "empty":
        rec("%s: sections with nothing to show are hidden, not filled with placeholders" % tag, all(not s["sections"][i]["visible"] for i in OPTIONAL) and "Nothing planned" not in s["body"], [i for i in OPTIONAL if s["sections"][i]["visible"]])
    if fx:
        body = s["body"]
        rec("%s: internal IDs not shown" % tag, "fxid-" not in body, "found fxid-")
        raw = RAW_ENUM.findall(body)
        rec("%s: no raw ENUM labels" % tag, not raw, raw[:5])
        if view == "home":
            sec = s["sections"]
            rec("%s: headings use the new names (MUSE RECOMMENDS, UPCOMING, MUSE IS TRACKING, ALL MATTERS)" % tag,
                all(sec[k]["heading"].strip() == v for k, v in (("focus", "MUSE RECOMMENDS"), ("upcoming", "UPCOMING"), ("in-progress", "MUSE IS TRACKING"), ("matters", "ALL MATTERS"))), {k: sec[k]["heading"] for k in sec})
            full_needs = pg.evaluate("document.querySelector('#needs-you').textContent")
            ask = pg.evaluate("(() => { const a=[...document.querySelectorAll('#needs-you .ask')].find(x=>x.innerText.includes('Fixture long ask without status')); if(!a) return null; const bs=[...a.querySelectorAll('button[data-act]')].map(b=>{const r=b.getBoundingClientRect(); return {t:b.innerText, w:r.width, right:r.right, h:r.height}}); return {bs, det: !!a.querySelector('details.more'), vw: document.documentElement.clientWidth}; })()")
            rec("%s: Needs You shows an item without a status, with its action buttons" % tag, bool(ask) and len(ask["bs"]) == 2, ask)
            rec("%s: Needs You: the whole message is reachable (folded behind Show details, never cut off)" % tag, bool(ask) and ask["det"] and "END-MARK-NEEDS" in full_needs and pg.evaluate("[...document.querySelectorAll('#needs-you .s')].every(e => getComputedStyle(e).webkitLineClamp === 'none')"), full_needs[-120:])
            rec("%s: Needs You buttons fit the screen and are comfortable to tap" % tag, bool(ask) and all(b["right"] <= ask["vw"] and b["h"] >= (40 if vp == "mobile" else 28) for b in ask["bs"]), ask)
            upv = pg.evaluate("[...document.querySelectorAll('#upcoming .body > .card-row, #upcoming .body > .day')].map(e => e.innerText).join('\\n')")
            hab = pg.evaluate("(() => { const d = document.querySelector('#upcoming details.more'); return d ? {sum: d.querySelector('summary').innerText, open: d.open, n: d.querySelectorAll('.card-row').length} : null; })()")
            ndl = pg.evaluate("[...document.querySelectorAll('#upcoming .body > .card-row .chip2')].filter(e => e.textContent === 'Deadline').length")
            rec("%s: formal deadlines keep a guaranteed place on Home even when events and routines are many" % tag, ndl >= 3, ndl)
            rec("%s: repeating routines are folded (not in the main rows) yet still counted and reachable" % tag, "Fixture daily habit" not in upv and bool(hab) and not hab["open"] and "Daily routines" in hab["sum"] and hab["n"] >= 4, hab)
            wk = pg.evaluate("document.querySelector('#timeline-full') && 1")
            trk = pg.evaluate("(() => { const r=[...document.querySelectorAll('#in-progress .trk')]; return {rows: r.length, text: document.querySelector('#in-progress').textContent, more: !!document.querySelector('#in-progress details.more')}; })()")
            rec("%s: Muse Is Tracking shows waiting work as a few real rows with progress/next step, not 'Waiting (N)'" % tag, 1 <= trk["rows"] <= 3 and "Waiting (" not in trk["text"] and ("Next:" in trk["text"] or "Supporting note" in trk["text"]), trk)
            rec("%s: hidden test/debug records stay out of the daily views" % tag, "Fixture hidden test thread" not in pg.evaluate("document.querySelector('#matters').textContent"))
            rec("%s: technical words are gone from Home counts and buttons (no 'thread(s)')" % tag, not re.search(r"thread", " ".join(pg.evaluate("[...document.querySelectorAll('#matters summary .n, #matters .btn, #matters summary')].filter(e => !e.closest('details.thread') || e.matches('summary .n')).map(e => e.matches('summary') && e.closest('details.thread') ? '' : e.textContent)")), re.I))
            rec("%s: misleading titles are gone (MUSE IS ON IT / CURRENT FOCUS / TODAY'S PLAN / COMING UP)" % tag, not any(x in body for x in ("MUSE IS ON IT", "CURRENT FOCUS", "TODAY'S PLAN", "COMING UP")))
            rec("%s: recommendation shows its linked thread's next step and an Open button" % tag, "Fixture next step" in sec["focus"]["text"] and pg.is_visible("#focus button[data-ui=open-thread]"), sec["focus"]["text"][:160])
            rec("%s: focus visible above the fold" % tag, sec["focus"]["top"] < VIEWPORTS[vp][1] * 0.6)
            rec("%s: hostile text rendered literally (escaped)" % tag, "<img src=x" in body)
            for k, (key, lim) in LIMITS.items():
                n_shown = pg.evaluate("document.querySelectorAll('#%s .body > .ask, #%s .body > .card-row, #%s .body > .item').length" % (k, k, k))
                rec("%s: %s first-screen shows <= %d items" % (tag, k, lim), n_shown <= lim, "shows %d" % n_shown)
            rec("%s: sensitive ask is flagged" % tag, "Sensitive" in sec["needs-you"]["text"])
            up = sec["upcoming"]["text"]
            rec("%s: upcoming shows today's plan (any status) together with the coming days, <= 8 rows" % tag, "Fixture plan tonight todo" in up and "Fixture plan morning active" in up and pg.evaluate("document.querySelectorAll('#upcoming .body > .card-row').length") <= 8, s["tlRows"])
            rec("%s: upcoming excludes tomorrow-only noise of done/missed/unplanned items" % tag, not any(x in up for x in ("Fixture plan done", "Fixture plan missed", "Fixture high priority unplanned")))
            rec("%s: missed plans are kept in a collapsed list, not lost" % tag, "Missed plans" in up)
            lists = up + sec["in-progress"]["text"] + sec["needs-you"]["text"]
            rec("%s: a task planned today and recommended appears once across the lists" % tag, lists.count("Fixture plan morning active") == 1, lists.count("Fixture plan morning active"))
            rec("%s: the recommended thread's rows are marked Recommended instead of looking unrelated" % tag, "Recommended" in up)
            rec("%s: priority never makes an unplanned task appear in Upcoming" % tag, "Fixture high priority unplanned" not in up)
            opened = pg.evaluate("[...document.querySelectorAll('#matters .body > details.area[open]')].length")
            rec("%s: All Matters areas are collapsed by default" % tag, opened == 0 and "Research" in sec["matters"]["text"], opened)
            rec("%s: archived threads with real open work are flagged, not hidden" % tag, "1 with open tasks" in sec["matters"]["text"], sec["matters"]["text"][-200:])
            wtxt = pg.evaluate("document.getElementById('thread-fxid-th-7').textContent")
            rec("%s: an archived thread that only has a background Waiting task is plain tracking, not a warning" % tag, "tracking" in wtxt and "Archived, but still attached" not in wtxt and "open" not in wtxt.split("Archived")[0], wtxt[:160])
            ip = pg.eval_on_selector_all("#in-progress .item .t", "e=>e.map(x=>x.innerText.trim())")
            rec("%s: the recommended task is not repeated in IN PROGRESS (link-based)" % tag, "Fixture recommended work" not in ip and "In progress: Fixture recommended work" in sec["focus"]["text"], ip)
            rec("%s: a similarly-titled but different task is NOT merged away" % tag, "Fixture recommended work copy" in ip, ip)
            icons = pg.evaluate("Promise.all([...document.querySelectorAll('link[rel~=icon],link[rel=apple-touch-icon]')].map(l => fetch(l.href).then(r => [l.getAttribute('href'), r.status, r.headers.get('content-type') || ''])))")
            rec("%s: the page declares an SVG icon, a 32px PNG and an apple-touch icon, all served as images" % tag, len(icons) == 3 and all(i[1] == 200 and i[2].startswith("image/") for i in icons), icons)
            rec("%s: theme-color is set for light and dark" % tag, pg.evaluate("document.querySelectorAll('meta[name=theme-color]').length") == 2)
            rec("%s: thread summaries carry no action buttons" % tag, pg.evaluate("document.querySelectorAll('details.thread > summary button[data-act]').length") == 0)
            rec("%s: no thread card shows a prominent 'Mark done' (archive is a secondary entry)" % tag, "Mark done" not in pg.evaluate("document.getElementById('matters').textContent"))
        if view == "timeline":
            tzs = {"Fixture tz offset EDT": "8:30 AM", "Fixture tz naive EDT": "2:30 PM", "Fixture tz offset EST": "10:00 AM", "Fixture tz naive EST": "10:00 AM",
                   "Fixture dst end naive": "9:00 AM", "Fixture dst end offset ok": "9:00 AM", "Fixture dst end slip": "8:00 AM",       # -04:00 after the fall-back is one hour early
                   "Fixture dst start naive": "10:00 AM", "Fixture dst start offset ok": "10:00 AM", "Fixture dst start slip": "11:00 AM",
                   "Fixture AoE deadline": "7:59 AM"}
            rec("%s: the Timeline states that times are Eastern Time (America/New_York)" % tag, "All times are Eastern Time (America/New_York)" in body, body[:120])
            rec("%s: the header states Eastern Time" % tag, "Eastern Time" in pg.inner_text("#today"), pg.inner_text("#today"))
            tzres = pg.evaluate("t => Object.fromEntries(Object.keys(t).map(k => [k, [...document.querySelectorAll('#timeline-full .tl')].filter(r => r.innerText.includes(k)).map(r => r.innerText)]))", tzs)
            badtz = {k: v for k, v in tzres.items() if not (len(v) == 1 and tzs[k] in v[0])}
            rec("%s: times show in America/New_York (EDT and EST, DST edges) even though this browser runs in UTC" % tag, not badtz, badtz)
            plan_rows = pg.evaluate("[...document.querySelectorAll('#timeline-full .tl')].filter(r=>r.innerText.includes('Fixture plan tomorrow')).map(r=>r.innerText)")
            rec("%s: planned task shown on its day, labelled Plan, without any invented clock time" % tag,
                len(plan_rows) == 1 and "Plan" in plan_rows[0] and not re.search(r"\d{1,2}:\d{2}", plan_rows[0].replace(plan_rows[0].split("\n")[0], "")), plan_rows)
            today_rows = pg.evaluate("[...document.querySelectorAll('#timeline-full .tl')].filter(r=>r.innerText.includes('Fixture plan tonight todo')).length")
            rec("%s: today's plan also visible in Timeline" % tag, today_rows == 1, today_rows)
            rows = pg.evaluate("[...document.querySelectorAll('#timeline-full .tl')].filter(r=>r.innerText.includes('Fixture shared')).length")
            rec("%s: same-thread/same-instant deadline+event shown once (de-duplicated)" % tag, rows == 1, "rows=%s" % rows)
            folded = pg.evaluate("[...document.querySelectorAll('#timeline-full .tl')].some(r=>r.innerText.includes('Fixture shared')&&r.innerText.includes('Reminder'))")
            rec("%s: reminder folded into its event; conservative 'Not confirmed' kept" % tag, folded and "Not confirmed" in body)
        if view == "week":
            wk = pg.evaluate("[...document.querySelectorAll('#week-days .wk-day')].map(d => ({date: d.getAttribute('data-date'), today: d.classList.contains('today'), text: d.innerText}))")
            tdy = call(base_url(), "/api/state")[1]["today"]
            dates = [d["date"] for d in wk]
            rec("%s: seven day columns starting today, consecutive, today highlighted" % tag, len(wk) == 7 and dates[0] == tdy and wk[0]["today"] and all((datetime.fromisoformat(dates[i + 1]) - datetime.fromisoformat(dates[i])).days == 1 for i in range(6)), dates)
            # clock times are optional: an item that has a real time shows it (in Eastern Time); date-only plans never get an invented one
            wi = pg.evaluate("[...document.querySelectorAll('#week-grid .wk-item')].map(e => ({k: e.className, t: (e.querySelector('.wk-time')||{}).innerText||'', x: e.innerText}))")
            clk = re.compile(r"\d{1,2}:\d{2}")
            rec("%s: items with a real time show it in the 7-day view" % tag, any(clk.search(i["t"]) for i in wi if " event" in " " + i["k"]), [i["t"] for i in wi][:12])
            rec("%s: date-only planned tasks show no invented clock time in the 7-day view" % tag, any(" plan" in " " + i["k"] for i in wi) and not any(clk.search(i["t"]) for i in wi if " plan" in " " + i["k"]), [i["t"] for i in wi if " plan" in " " + i["k"]])
            wtz = {"Fixture tz offset EDT": "8:30 AM", "Fixture tz naive EDT": "2:30 PM", "Fixture tz offset EST": "10:00 AM", "Fixture AoE deadline": "7:59 AM"}
            wbad = {k: v for k in wtz for v in [[i["x"] for i in wi if k in i["x"]]] if v and wtz[k] not in v[0]}
            rec("%s: clock times in the 7-day view are Eastern Time even though this browser runs in UTC" % tag, not wbad, wbad)
            allst = call(base_url(), "/api/state")[1]
            wrong = []
            for e in allst["schedule"]:
                if e["id"] in ("fxid-s-neg", "fxid-s-1", "fxid-s-2", "fxid-s-3", "fxid-s-4", "fxid-s-5"):
                    want = datetime.fromtimestamp(e["when_ts"], NYZ).date().isoformat()
                    col = [d for d in wk if d["date"] == want]
                    if want in dates and not (col and e["title"] in col[0]["text"]): wrong.append((e["title"], want))
            rec("%s: events sit in the column of their Eastern-Time day" % tag, not wrong, wrong)
            plan = [d for d in wk if d["today"]][0]["text"]
            rec("%s: planned tasks (date only) appear under their day labelled Plan" % tag, "Fixture plan tonight todo" in plan and "Plan" in plan, plan[:160])
            rec("%s: items link to their thread and the view is read-only" % tag, pg.evaluate("document.querySelectorAll('#week-grid a.tlink').length") > 0 and pg.evaluate("document.querySelectorAll('#week-grid button[data-act]').length") == 0)
            rec("%s: deadlines and reminders are labelled Due / Reminder" % tag, "Due" in s["sections"]["week-grid"]["text"] and "Reminder" in s["sections"]["week-grid"]["text"])
            if vp == "mobile":
                cols = pg.evaluate("getComputedStyle(document.getElementById('week-days')).gridTemplateColumns.split(' ').length")
                rec("%s: on a phone the days stack in one column" % tag, cols == 1, cols)
        if view == "log":
            n = pg.evaluate("document.querySelectorAll('#log .entry').length")
            rec("%s: log default page <= 10 entries" % tag, n <= 10, n)
        if view == "system":
            chips = pg.evaluate("[...document.querySelectorAll('#view-system .tag')].filter(e => e.textContent.trim() === 'Unknown').map(e => e.className)")
            rec("%s: an unknown status is shown as Unknown and never in green" % tag, bool(chips) and not any("green" in c for c in chips), chips)
            tdbg = pg.evaluate("[...document.querySelectorAll('#view-system details.more > summary')].map(e => e.textContent.trim())")
            rec("%s: System keeps test/debug items searchable, folded, and shows a plain status first" % tag, any(x.startswith("Test & debug items") for x in tdbg) and "reporting normally" in pg.evaluate("document.querySelector('#system-status').innerText"), tdbg)
            full = pg.evaluate("document.body.textContent").lower()          # the list is folded by default; its content must still be there
            rec("%s: routines grouped by cadence/time of day (folded by default)" % tag, all(x in full for x in ("always on", "weekly")) and "fixture once reminder" not in full and pg.evaluate("!document.querySelector('#routines details.more').open"))
    return s


def theme_checks(pg, vp, out):
    LUM = """() => { const parse=c=>c.match(/[\\d.]+/g).map(Number), lin=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};
      const L=c=>{const [r,g,b]=parse(c);return 0.2126*lin(r)+0.7152*lin(g)+0.0722*lin(b)};
      const bg=getComputedStyle(document.body).backgroundColor, fg=getComputedStyle(document.body).color;
      const x=L(fg),y=L(bg); return {bg, ratio:(Math.max(x,y)+0.05)/(Math.min(x,y)+0.05)}; }"""
    go(pg, "home")
    pg.evaluate("localStorage.removeItem('muse-theme'); document.documentElement.removeAttribute('data-theme')"); pg.reload(wait_until="load"); pg.wait_for_timeout(600)
    light = pg.evaluate(LUM)
    if pg.get_attribute("#theme-toggle", "aria-pressed") == "false": pg.click("#theme-toggle")
    pg.wait_for_timeout(300); dark = pg.evaluate(LUM)
    rec("theme/%s: toggle switches theme" % vp, light["bg"] != dark["bg"])
    rec("theme/%s: contrast >= 4.5:1 in both themes" % vp, light["ratio"] >= 4.5 and dark["ratio"] >= 4.5, "%.1f / %.1f" % (light["ratio"], dark["ratio"]))
    pg.reload(wait_until="load"); pg.wait_for_timeout(700)
    rec("theme/%s: choice persists across reload" % vp, pg.evaluate(LUM)["bg"] == dark["bg"])
    for v in VIEWS:
        go(pg, v); ov = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
        if ov: rec("theme/%s/%s: dark theme no horizontal scroll" % (vp, v), False)
    pg.screenshot(path=os.path.join(out, "dark-%s-home-fold.png" % vp)); go(pg, "home"); pg.screenshot(path=os.path.join(out, "dark-%s-home-full.png" % vp), full_page=True)
    pg.evaluate("localStorage.removeItem('muse-theme')")


NYZ = None
_BASE = [""]
def base_url(): return _BASE[0]


def week_checks(browser, base):
    posts = []
    ctx, pg, st = open_page(browser, "desktop", base)
    today = call(base, "/api/state")[1]["today"]
    pg.evaluate("location.hash='#week'"); pg.wait_for_timeout(800)
    dates = lambda: pg.evaluate("[...document.querySelectorAll('#week-days .wk-day')].map(d => d.getAttribute('data-date'))")
    rec("week: Previous is disabled on the current week and Today is disabled", pg.is_disabled("#week-grid button[data-ui=week-prev]") and pg.is_disabled("#week-grid button[data-ui=week-today]"))
    pg.click("#week-grid button[data-ui=week-next]"); pg.wait_for_timeout(500)
    d1 = dates(); nxt = (datetime.fromisoformat(today) + timedelta(days=7)).date().isoformat()
    rec("week: Next moves seven days ahead and updates the link", d1[0] == nxt and pg.evaluate("location.hash") == "#week=" + nxt and not pg.is_disabled("#week-grid button[data-ui=week-prev]"), (d1[0], pg.evaluate("location.hash")))
    pg.click("#week-grid button[data-ui=week-prev]"); pg.wait_for_timeout(400)
    rec("week: Previous returns to the current week", dates()[0] == today)
    pg.click("#week-grid button[data-ui=week-next]"); pg.click("#week-grid button[data-ui=week-today]"); pg.wait_for_timeout(400)
    rec("week: Today resets the view", dates()[0] == today and pg.evaluate("location.hash") == "#week")
    # weeks around the real DST changes: days follow Eastern Time, whatever this browser's zone is
    for kind, titles in (("end", {"Fixture dst end naive": 0, "Fixture dst end offset ok": 0, "Fixture dst end slip": 0, "Fixture dst end late": 0, "Fixture dst end utc": -1}),
                         ("start", {"Fixture dst start naive": 0, "Fixture dst start offset ok": 0, "Fixture dst start slip": 0})):
        d = next_dst(kind); start = (datetime.fromisoformat(d) - timedelta(days=2)).date().isoformat()
        pg.goto(base + "/#week=" + start); pg.wait_for_timeout(1500)
        cols = pg.evaluate("[...document.querySelectorAll('#week-days .wk-day')].map(c => ({date: c.getAttribute('data-date'), text: c.innerText}))")
        ds = [c["date"] for c in cols]
        rec("week: the week containing the %s DST change has seven consecutive dates including %s" % (kind, d), len(cols) == 7 and d in ds and all((datetime.fromisoformat(ds[i + 1]) - datetime.fromisoformat(ds[i])).days == 1 for i in range(6)), ds)
        bad = []
        for title, shift in titles.items():
            want = (datetime.fromisoformat(d) + timedelta(days=shift)).date().isoformat()
            col = [c for c in cols if c["date"] == want]
            if not (col and title in col[0]["text"]): bad.append((title, want))
        rec("week: events around the %s DST change land on the correct Eastern day (incl. late evening and UTC-stored times)" % kind, not bad, bad)
    rec("week: no JS errors", not st["errors"], "; ".join(st["errors"]))
    ctx.close()
    ctx, pg, st = open_page(browser, "mobile", base)
    pg.evaluate("location.hash='#week'"); pg.wait_for_timeout(900)
    ov = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    pg.screenshot(path=os.path.join(OUT_DIR[0], "week-mobile-full.png"), full_page=True)
    rec("week: phone layout has no horizontal overflow", not ov)
    ctx.close()


def thread_card(pg, title):
    """Open a thread through the unified locate mechanism (hash) and return its selector."""
    tid = {"Fixture thread %d" % i: "fxid-th-%d" % i for i in range(1, 9)}[title]
    go(pg, "home"); pg.wait_for_selector("#matters details.area", timeout=8000)
    pg.evaluate("location.hash='#thread=%s'" % tid); pg.wait_for_timeout(600)
    sel = "#thread-%s" % tid
    pg.wait_for_selector(sel + "[open]", timeout=4000)
    return sel


def actions_for(base, thread):
    return [a for a in call(base, "/api/state")[1]["actions"] if a["type"] == "ui_action" and a["target"] == thread]


def ui_action_checks(browser, base, mtoken, htoken):
    posts = []
    ctx, pg, st = open_page(browser, "desktop", base, htoken, posts)
    card = thread_card(pg, "Fixture thread 3")
    txt = pg.inner_text(card)
    rec("ui_actions: Muse-declared buttons are rendered on the thread", all(x in txt for x in ("Fixture book it", "Fixture nudge me", "Fixture risky ask")))
    rec("ui_actions: expired action is not shown", "Fixture expired action" not in pg.inner_text("#matters"))
    n0 = len(posts)
    pg.click(card + " button[data-ui=ua-start]"); pg.wait_for_selector(card + " button[data-ui=ua-pick]")
    rec("ui_actions: multi-step choice stays local (nothing sent after start)", len(posts) == n0)
    pg.click(card + " button[data-ui=ua-pick]:has-text('Fixture morning')"); pg.wait_for_selector(card + " button[data-act=ui_action]:has-text('Confirm')")
    rec("ui_actions: reaches confirm step locally, still nothing sent", len(posts) == n0 and "Fixture morning" in pg.inner_text(card))
    pg.click(card + " button[data-ui=ua-back]"); pg.wait_for_selector(card + " button[data-ui=ua-pick]")
    pg.click(card + " button[data-ui=ua-pick]:has-text('Fixture afternoon')"); pg.wait_for_selector(card + " button[data-act=ui_action]:has-text('Confirm')")
    with pg.expect_response(lambda r: r.url.endswith("/api/action")) as ri:
        pg.dblclick(card + " button[data-act=ui_action]:has-text('Confirm')")
    pg.wait_for_timeout(1500)
    acts = actions_for(base, "fxid-th-3")
    rec("ui_actions: single structured submit accepted by backend", ri.value.status == 200 and len(acts) == 1 and acts[0]["params"]["intent"] == "schedule_fixture"
        and acts[0]["params"]["selection"] == {"slot": "pm"}, acts)
    rec("ui_actions: double click creates one action only", len(acts) == 1)
    card = thread_card(pg, "Fixture thread 3")
    rec("ui_actions: immediate 'accepted' status shown (waiting for Muse)", "Submitted · waiting for Muse" in pg.inner_text(card))
    rec("ui_actions: action does not leak to other threads", not actions_for(base, "fxid-th-1") and "Submitted" not in pg.inner_text("#matters details#thread-fxid-th-1"))
    aid = acts[0]["id"]
    call(base, "/api/update", "POST", {"actions_seen": aid}, mtoken); pg.wait_for_timeout(6500)
    rec("ui_actions: 'Muse read it' status shown", "Muse has read it" in pg.inner_text(thread_card(pg, "Fixture thread 3")))
    call(base, "/api/update", "POST", {"action_results": [{"id": aid, "status": "completed", "note": "Fixture booked"}]}, mtoken); pg.wait_for_timeout(6500)
    rec("ui_actions: completion shown only after Muse reports it", "✓ Done: Fixture booked" in pg.inner_text(thread_card(pg, "Fixture thread 3")))
    # sensitive declared action -> protected dialog, nothing sent before confirmation
    card = thread_card(pg, "Fixture thread 3"); n1 = len(posts)
    pg.click(card + " button[data-act=ui_action]:has-text('Fixture risky ask')"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    rec("ui_actions: sensitive action requires dialog, nothing sent yet", len(posts) == n1)
    pg.click("#muse-actions-root [role=dialog] button:has-text('Cancel')"); pg.wait_for_timeout(500)
    rec("ui_actions: cancelling the sensitive dialog sends nothing", len(posts) == n1 and not [a for a in actions_for(base, "fxid-th-3") if a["params"].get("intent") == "risky_fixture"])
    # network failure must be explicit, never fake success
    pg.route("**/api/action", lambda r: r.abort())
    pg.click(card + " button[data-act=ui_action]:has-text('Fixture nudge me')"); pg.wait_for_timeout(1500)
    rec("ui_actions: network failure is reported and no pending state is faked", pg.is_visible("#muse-actions-root .ma-toast.bad") and "Network error" in pg.inner_text("#muse-actions-root")
        and not [a for a in actions_for(base, "fxid-th-3") if a["params"].get("intent") == "nudge_fixture"])
    pg.unroute("**/api/action")
    # Muse withdraws the declarations: they disappear and cannot be submitted
    call(base, "/api/update", "POST", {"threads": [{"id": "fxid-th-3", "ui_actions": []}]}, mtoken); pg.wait_for_timeout(6500)
    rec("ui_actions: withdrawn actions disappear from the UI", "Fixture nudge me" not in pg.inner_text("#matters"))
    rec("ui_actions: withdrawn/forged submit rejected by backend", call(base, "/api/action", "POST", {"type": "ui_action", "section": "threads", "id": "fxid-th-3",
        "params": {"ui_action": "fx_nudge", "selection": {}}}, htoken)[0] == 422)
    unexpected = [e for e in st["errors"] if "/api/action" not in e and "ERR_FAILED" not in e]     # the aborted request above is intentional
    rec("ui_actions: no errors during ui_action flow", not unexpected, "; ".join(unexpected))
    ctx.close()
    # mobile: same local flow fits the screen
    call(base, "/api/update", "POST", {"threads": [{"id": "fxid-th-3", "ui_actions": [{"id": "fx_m", "label": "Fixture mobile pick", "intent": "mobile_fixture",
        "steps": [{"id": "when", "prompt": "Fixture when?", "choices": [{"value": "a", "label": "Choice A"}, {"value": "b", "label": "Choice B"}]}]}]}]}, mtoken)
    ctx, pg, st = open_page(browser, "mobile", base, htoken)
    card = thread_card(pg, "Fixture thread 3")
    pg.click(card + " button[data-ui=ua-start]"); pg.wait_for_selector(card + " button[data-ui=ua-pick]")
    ov1 = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    pg.click(card + " button[data-ui=ua-pick]:has-text('Choice A')"); pg.wait_for_selector(card + " button[data-act=ui_action]")
    ov2 = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    rec("ui_actions: mobile multi-step flow works without horizontal scroll", not ov1 and not ov2 and not st["errors"], "; ".join(st["errors"]))
    ctx.close()


def ctx_post(base, token, event, minutes_ago):
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).astimezone(timezone(timedelta(hours=-4))).isoformat(timespec="seconds")
    return call(base, "/api/context/events", "POST", {"event": event, "device": "iphone", "ts": ts}, token)


def context_checks(browser, base, mtoken, ctoken, htoken):
    rec("context: unauthenticated event rejected (401)", call(base, "/api/context/events", "POST", {"event": "arrived_home", "ts": iso()})[0] == 401)
    rec("context: Muse/human tokens cannot post events", call(base, "/api/context/events", "POST", {"event": "arrived_home", "ts": iso()}, mtoken)[0] == 401
        and call(base, "/api/context/events", "POST", {"event": "arrived_home", "ts": iso()}, htoken)[0] == 401)
    rec("context: chronicle token cannot publish or click", call(base, "/api/update", "POST", {"heartbeat": True}, ctoken)[0] == 401
        and call(base, "/api/action", "POST", {"type": "done", "section": "queue", "id": "x"}, ctoken)[0] == 401)
    rec("context: free-form instruction fields rejected", call(base, "/api/context/events", "POST", {"event": "arrived_home", "ts": iso(), "cmd": "x"}, ctoken)[0] == 422)
    sel = "#context-line"
    ctx, pg, st = open_page(browser, "desktop", base)
    go(pg, "home")
    rec("context: no line shown when there is no event", not pg.is_visible(sel))
    ctx_post(base, ctoken, "left_office", 45)                                     # older than the TTL
    pg.wait_for_timeout(6500)
    rec("context: stale event (beyond TTL) is not shown as live", not pg.is_visible(sel))
    r = ctx_post(base, ctoken, "arrived_home", 2)
    rec("context: valid fresh event accepted", r[0] == 200 and r[1].get("stored"), r)
    pg.wait_for_timeout(6500)
    txt = pg.inner_text(sel) if pg.is_visible(sel) else ""
    rec("context: fresh event shown with source, action and time", "Chronicle detected" in txt and "entered Home geofence" in txt and re.search(r"\d{1,2}:\d{2}", txt), txt)
    rec("context: wording never claims the user is currently there", not re.search(r"(you are|you're|currently|now at|is home|at home)", txt, re.I), txt)
    ctx_post(base, ctoken, "left_home", 30)                                       # arrives late, happened earlier
    pg.wait_for_timeout(6500)
    rec("context: out-of-order older event does not replace the newer state", "entered Home geofence" in (pg.inner_text(sel) if pg.is_visible(sel) else ""))
    ctx_post(base, ctoken, "arrived_home", 0.1)
    rec("context: a double fire (same event within 30 s) is not stored twice", ctx_post(base, ctoken, "arrived_home", 0.1)[1].get("duplicate") is True)
    rec("context: no JS errors", not st["errors"], "; ".join(st["errors"]))
    ctx.close()
    ctx, pg, st = open_page(browser, "mobile", base)
    go(pg, "home"); pg.wait_for_timeout(500)
    ov = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    box = pg.eval_on_selector(sel, "e=>{const r=e.getBoundingClientRect();return [r.left,r.right,innerWidth]}") if pg.is_visible(sel) else None
    rec("context: mobile layout fits (visible, no overflow)", box is not None and not ov and box[0] >= 0 and box[1] <= box[2], box)
    pg.screenshot(path=os.path.join(OUT_DIR[0], "context-mobile-fold.png"))
    ctx.close()


OUT_DIR = [""]


def st_of(base, sec, rid):
    return next(x for x in call(base, "/api/state")[1][sec] if x["id"] == rid)


def open_sec(pg, card):
    if pg.get_attribute(card + " details.sec", "open") is None:
        pg.click(card + " details.sec > summary")
    pg.wait_for_selector(card + " details.sec[open] button", timeout=3000)


def papers_checks(browser, base, mtoken, htoken):
    st0 = call(base, "/api/state")[1]; nq = len(st0["queue"])
    for vp in VIEWPORTS:
        posts = []
        ctx, pg, st = open_page(browser, vp, base, htoken, posts)
        go(pg, "papers"); pg.wait_for_selector("#papers .paper", timeout=8000); pg.wait_for_timeout(500)
        tag = "papers/%s" % vp
        rec("%s: Today shows the 5 picks, 4 filter tabs, no overflow" % tag, pg.locator("#papers .paper").count() == 5 and pg.locator("#papers button[data-ui=pap-tab]").count() == 4 and not pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"))
        rec("%s: hostile text is rendered literally, nothing executed" % tag, "<img src=x" in pg.inner_text("#papers") and pg.evaluate("window.__xss === undefined"))
        links = pg.evaluate("[...document.querySelectorAll('#papers a[href]')].map(a => [a.href, a.rel, a.target])")
        okhost = lambda u: re.match(r"^https://(arxiv\.org|huggingface\.co|scholar\.google\.com)/", u) is not None
        rec("%s: every outbound link is https, on a paper host, noopener, new tab" % tag, links and all(okhost(u) and "noopener" in r and t == "_blank" for u, r, t in links), links[:3])
        card1 = pg.locator("#papers .paper").nth(0)
        t1 = card1.inner_text()
        rec("%s: card shows title, authors, date, reason, verified quote, project, abstract, 3 sources" % tag,
            "Fixture paper 1" in t1 and "Fixture Author 1" in t1 and "+1" in t1 and "Published" in t1 and "Muse's reason:" in t1 and "Fixture quote sentence really is in the abstract." in t1 and "Matches: Fixture thread 1" in t1
            and "no-such-project" not in t1 and card1.locator(".psrc a").count() == 3 and card1.locator("details.more").count() == 1, t1[:200])
        c2 = pg.locator("#papers .paper").nth(1).inner_text()
        rec("%s: an unverifiable quote is flagged and its text is NOT shown as fact" % tag, "Quote not found" in c2 and "This quote is not in the abstract." not in c2, c2[:160])
        # light feedback: Save -> Save again (undo) -> Not relevant hides -> undo from the hidden list
        def status_of(pid): return {p["id"]: p["status"] for d in call(base, "/api/papers?days=30")[1]["days"] for p in d["papers"]}[pid]
        pid = "arxiv:2610.00701"
        card1.locator("button[data-paper-action=save]").click(); pg.wait_for_timeout(2300)
        rec("%s: Save is recorded and the button shows pressed" % tag, status_of(pid) == "saved" and pg.locator("#papers .paper").nth(0).locator("button[data-paper-action=save]").get_attribute("aria-pressed") == "true")
        pg.locator("#papers .paper").nth(0).locator("button[data-paper-action=save]").click(); pg.wait_for_timeout(2300)
        rec("%s: pressing Save again undoes it" % tag, status_of(pid) == "recommended")
        pg.locator("#papers .paper").nth(0).locator("button[data-paper-action=not_relevant]").click(); pg.wait_for_timeout(2300)
        rec("%s: Not relevant hides the card from Today but keeps it undoable" % tag, status_of(pid) == "not_relevant" and pg.locator("#papers .paper:not(.muted)").count() == 4 and "1 hidden as not relevant" in pg.inner_text("#papers"))
        pg.evaluate("document.querySelector('#papers details[data-key=pap-hidden]').open = true"); pg.wait_for_timeout(200)
        pg.locator("#papers details[data-key=pap-hidden] button[data-paper-action=not_relevant]").click(); pg.wait_for_timeout(2300)
        rec("%s: undo from the hidden list restores it" % tag, status_of(pid) == "recommended" and pg.locator("#papers .paper:not(.muted)").count() == 5)
        pg.locator("#papers .paper").nth(2).locator("button[data-paper-action=read_later]").click(); pg.wait_for_timeout(2300)
        pg.click("#papers button[data-tab=read_later]"); pg.wait_for_timeout(400)
        rec("%s: Read later tab lists it" % tag, pg.locator("#papers .paper").count() == 1)
        pg.click("#papers button[data-tab=history]"); pg.wait_for_timeout(400)
        days = pg.evaluate("[...document.querySelectorAll('#papers .body > details.more > summary')].map(e => e.textContent.trim())")
        rec("%s: History groups by day and says honestly when a day had no picks" % tag, len(days) == 3 and any("no picks" in d for d in days) and any("5 picks" in d for d in days) and any("2 picks" in d for d in days), days)
        pg.evaluate("[...document.querySelectorAll('#papers details.more')].forEach(d => d.open = true)")
        rec("%s: the empty day shows Muse's note" % tag, "Fixture empty day" in pg.inner_text("#papers"))
        if vp == "mobile":
            small = pg.evaluate("[...document.querySelectorAll('#papers button[data-paper-action]')].filter(b => b.getBoundingClientRect().height > 0 && (b.getBoundingClientRect().height < 40 || b.getBoundingClientRect().right > innerWidth)).length")
            rec("%s: feedback buttons are tappable and fit the phone" % tag, small == 0, small)
        rec("%s: no JS errors, no bad requests" % tag, not st["errors"] and not st["bad_requests"], "; ".join(st["errors"] + st["bad_requests"])[:200])
        ctx.close()
        for p in ("arxiv:2610.00703",): call(base, "/api/action", "POST", {"type": "reopen", "section": "papers", "id": p}, htoken)
    ctx, pg, st = open_page(browser, "desktop", base, htoken, [])
    for p in [x["id"] for d in call(base, "/api/papers?days=30")[1]["days"] if d["date"] == st0["today"] for x in d["papers"]]:
        call(base, "/api/action", "POST", {"type": "not_relevant", "section": "papers", "id": p}, htoken)
    go(pg, "papers"); pg.wait_for_timeout(2500)
    rec("papers: when every pick is rated not relevant the page says so instead of staying blank", "Everything from today is hidden" in pg.inner_text("#papers"), pg.inner_text("#papers")[:140])
    for p in [x["id"] for d in call(base, "/api/papers?days=30")[1]["days"] if d["date"] == st0["today"] for x in d["papers"]]:
        call(base, "/api/action", "POST", {"type": "reopen", "section": "papers", "id": p}, htoken)
    ctx.close()
    rec("papers: rating papers never creates tasks", len(call(base, "/api/state")[1]["queue"]) == nq)
    code, body = call(base, "/api/action", "POST", {"type": "save", "section": "papers", "id": "arxiv:2610.00701"})
    rec("papers: rating without the human token is rejected", code == 401, code)
    code, body = call(base, "/api/update", "POST", {"papers": [{"id": "x", "title": "A long enough title for a link test", "rec_date": st0["today"], "reason": "r", "sources": [{"name": "other", "url": "javascript:alert(1)"}]}]}, mtoken)
    rec("papers: a javascript: or non-https source is rejected by the server", code == 422, code)


def monitor_checks(browser, base):
    origin = re.match(r"https?://[^/]+", base).group(0)
    for w, hgt in ((1920, 1080), (1366, 768)):
        ctx = browser.new_context(viewport={"width": w, "height": hgt}, service_workers="block"); pg = ctx.new_page()
        errs, methods = [], []
        pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("request", lambda r: methods.append((r.method, r.url)) if r.url.startswith(origin) else None)
        pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(2000)
        tag = "monitor/%dx%d" % (w, hgt)
        r = pg.evaluate("""() => ({sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight, iw: innerWidth, ih: innerHeight,
          over: [...document.querySelectorAll('.rows')].filter(e => e.scrollHeight > e.clientHeight + 1).map(e => e.parentElement.id),
          clock: document.getElementById('clock').textContent, focus: (document.querySelector('#p-focus .ft') || {}).textContent || '',
          panels: [...document.querySelectorAll('main:not([hidden]) .panel:not([hidden])')].filter(e => !e.querySelector('.rows').textContent.trim()).map(e => e.id),
          ages: [...document.querySelectorAll('.panel h2 .age')].map(e => e.textContent),
          sideOut: [...document.querySelectorAll('#over-main .row .side')].filter(e => { const a = e.getBoundingClientRect(), b = e.closest('.row').getBoundingClientRect(); return a.left < b.left - 2 || a.right > b.right + 2 || a.top < b.top - 2 || a.bottom > b.bottom + 2; }).length,
          glass: [...document.querySelectorAll('#over-main *')].filter(e => getComputedStyle(e).backdropFilter !== 'none').length,
          countsH: Math.round(document.getElementById('counts').getBoundingClientRect().height),
          box: (() => { const b = document.getElementById('screen').getBoundingClientRect(); return [Math.round(b.right), Math.round(b.bottom)]; })()})""")
        rec("%s: fits the screen with no page scrolling" % tag, r["sw"] <= r["iw"] and r["sh"] <= r["ih"] and r["box"][0] <= w + 1 and r["box"][1] <= hgt + 1, r)
        rec("%s: nothing is cut off inside a panel (overflow becomes '+N more')" % tag, not r["over"], r["over"])
        rec("%s: shows the clock, the recommendation and non-empty panels" % tag, re.match(r"^\d\d:\d\d$", r["clock"]) is not None and bool(r["focus"]) and not r["panels"], r)
        rec("%s: the overview's row labels stay inside their rows, nothing picks up the focus view's styles, the header stays on one line" % tag, r["sideOut"] == 0 and r["glass"] == 0 and r["countsH"] < 60, (r["sideOut"], r["glass"], r["countsH"]))
        rec("%s: panels show when they last changed (a label, never a hidden row)" % tag, bool(r["ages"]) and all(re.match(r"^changed (just now|.+ ago)$", a) for a in r["ages"]), r["ages"])
        rec("%s: read-only, only GET requests, no console errors" % tag, all(m == "GET" for m, _ in methods) and not errs, (methods[:5], errs[:3]))
        ctx.close()
    # a wall display picks up a new release by itself: no reload while the files are unchanged, a reload as soon as one changes
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, service_workers="block"); pg = ctx.new_page()
    seen = {"n": 0, "changed": False}
    def serve(route):
        if route.request.resource_type == "fetch":
            seen["n"] += 1
        resp = route.fetch()
        body = resp.text() + ("\n/* a new release */" if seen["changed"] and route.request.resource_type == "fetch" else "")
        route.fulfill(response=resp, body=body)
    pg.route("**/static/monitor.js", serve)
    pg.goto(base + "/static/monitor.html?vcheck=1000", wait_until="load"); pg.wait_for_timeout(500)
    pg.evaluate("window.__marker = 1"); pg.wait_for_timeout(4500)
    rec("monitor/self-reload: it checks its own files and does NOT reload while nothing changed", seen["n"] >= 3 and pg.evaluate("window.__marker === 1"), seen["n"])
    seen["changed"] = True; pg.wait_for_timeout(4500)
    rec("monitor/self-reload: it reloads by itself once a file has changed, and keeps working", pg.evaluate("window.__marker === undefined") and re.match(r"^\d\d:\d\d$", pg.evaluate("document.getElementById('clock').textContent")) is not None)
    ctx.close()


def work_checks(browser, base, mtoken, ctoken):
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(call(base, "/api/work")[1]["tz"]); y = (datetime.now(tz) - timedelta(days=1)).date()
    at = lambda hh, mm=0: datetime(y.year, y.month, y.day, hh, mm, tzinfo=tz).isoformat()
    for ev, t in (("arrived_office", at(9)), ("left_office", at(17, 30))):
        call(base, "/api/context/events", "POST", {"event": ev, "ts": t}, ctoken)
    day = {"date": y.isoformat(), "device": "gatebook", "first_active": at(9, 10), "last_active": at(21), "active_minutes": 470, "total_samples": 500,
           "categories": {"code": 300, "meeting": 90}, "spans": [[at(9, 10), at(12)], [at(13), at(17)], [at(20), at(21)]]}
    rec("work: aggregates are accepted with the chronicle token only", call(base, "/api/work/days", "POST", {"days": [day]}, ctoken)[0] == 200
        and call(base, "/api/work/days", "POST", {"days": [day]})[0] == 401 and call(base, "/api/work/days", "POST", {"days": [day]}, mtoken)[0] == 401)
    rec("work: app names, domains and unknown categories are rejected", call(base, "/api/work/days", "POST", {"days": [dict(day, top_apps=[{"app": "x", "minutes": 1}])]}, ctoken)[0] == 422
        and call(base, "/api/work/days", "POST", {"days": [dict(day, categories={"SomeApp": 5})]}, ctoken)[0] == 422)
    d = call(base, "/api/work?from=%s&to=%s" % (y, y))[1]["days"][0]
    rec("work: office hours and computer time inside the office are computed on the server", d["office_minutes"] == 510 and d["office_active_minutes"] == 410 and d["computer_active_minutes"] == 470, d)
    for vp in VIEWPORTS:
        ctx, pg, st = open_page(browser, vp, base, None, [])
        pg.evaluate("location.hash='#week'"); pg.wait_for_timeout(1200)
        r = pg.evaluate("""() => ({rows: document.querySelectorAll('#work .wrow').length, txt: document.getElementById('work').innerText, hs: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1})""")
        tag = "work/%s" % vp
        rec("%s: the week view lists 7 days with office hours" % tag, r["rows"] == 7 and "8h 30m at office" in r["txt"] and "6h 50m on computer there" in r["txt"], r["txt"][:160])
        rec("%s: no horizontal scroll and no page errors" % tag, not r["hs"] and not st["errors"] and not st["bad_requests"], (st["errors"][:2], st["bad_requests"][:2]))
        ctx.close()
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, service_workers="block"); pg = ctx.new_page()
    pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(1800)
    r = pg.evaluate("() => ({c: document.getElementById('counts').innerText, over: document.getElementById('counts').scrollWidth > document.getElementById('counts').clientWidth + 1, sh: document.documentElement.scrollHeight, ih: innerHeight})")
    rec("work/monitor: the header shows office hours (or makes room for an alert) and still fits", ("at office \u00b7 7d" in r["c"] or "clash" in r["c"] or "to check" in r["c"]) and not r["over"] and r["sh"] <= r["ih"], r)
    ctx.close()


def lines_checks(browser, base, mtoken):
    """Research threads: a bet, directions with their gate, the few tasks that matter now; the rest folded."""
    iso = lambda d: d.isoformat(timespec="seconds")
    due = iso(datetime.now(timezone.utc) + timedelta(days=63))
    summary = " ".join("Sentence %d of a long research summary that should be folded, not printed in full on the card." % i for i in range(1, 9))
    up, _ = call(base, "/api/update", "POST", {
        "threads": [{"id": "lnx-th", "title": "LINES-FIXTURE Self-evolving agent", "area": "research", "status": "active", "bet": "Skill uptake on a local 27B model", "summary": summary, "next_step": "Run the first baseline"}],
        "lines": [{"id": "lnx-a", "thread": "lnx-th", "title": "LINES-FIXTURE Baseline line", "status": "active", "clarity": "converging", "gate": "baseline logs are complete", "order": 1},
                  {"id": "lnx-b", "thread": "lnx-th", "title": "LINES-FIXTURE Memory line", "status": "active", "clarity": "executing", "gate": "dev evaluation has results", "order": 2},
                  {"id": "lnx-p", "thread": "lnx-th", "title": "LINES-FIXTURE Parked line", "status": "parked", "gate": "C1 and C2 evidence", "why": "waits for the evaluation results", "order": 3},
                  {"id": "lnx-d", "thread": "lnx-th", "title": "LINES-FIXTURE Dead line", "status": "dead", "why": "ablation showed no effect", "order": 4}],
        "queue": [{"id": "lnx-q%d" % i, "title": "LINES-FIXTURE task %d" % i, "thread": "lnx-th", "line": "lnx-a", "status": "todo", "order": i} for i in range(1, 6)]
                 + [{"id": "lnx-qw", "title": "LINES-FIXTURE waiting task", "thread": "lnx-th", "line": "lnx-a", "status": "waiting"},
                    {"id": "lnx-qb", "title": "LINES-FIXTURE memory task", "thread": "lnx-th", "line": "lnx-b", "status": "active"},
                    {"id": "lnx-qp", "title": "LINES-FIXTURE parked task", "thread": "lnx-th", "line": "lnx-p", "status": "todo"},
                    {"id": "lnx-ql", "title": "LINES-FIXTURE loose task", "thread": "lnx-th", "status": "todo"}],
        "deadlines": [{"id": "lnx-dl", "title": "LINES-FIXTURE submission", "thread": "lnx-th", "due": due, "status": "open"}]}, mtoken)
    rec("lines: Muse can publish a bet, lines with gates and tasks that join a line", up == 200, up)


    bad = call(base, "/api/update", "POST", {"lines": [{"id": "lnx-x", "thread": "lnx-th", "title": "x", "status": "dead"}]}, mtoken)[0]
    rec("lines: killing a line without a reason is refused", bad == 422, bad)
    for vp in VIEWPORTS:
        ctx, pg, st = open_page(browser, vp, base, None, [])
        go(pg, "home"); pg.wait_for_selector("#matters details.area", timeout=8000)
        pg.evaluate("location.hash='#thread=lnx-th'"); pg.wait_for_timeout(800)
        pg.wait_for_selector("#thread-lnx-th[open]", timeout=4000)
        r = pg.evaluate("""() => { const c = document.getElementById('thread-lnx-th'), vis = e => !!(e.offsetWidth || e.offsetHeight);
            const act = [...c.querySelectorAll('.ln-active')], t = c.innerText;
            const folds = [...c.querySelectorAll('details.fold')], f = x => folds.find(d => d.querySelector('summary').innerText.indexOf(x) === 0);
            const rows = e => [...e.querySelectorAll('.rel-row')].filter(r => !r.closest('details.fold:not([open])')).length;
            return {bet: (c.querySelector('.bet-t') || {}).innerText, nAct: act.length, gate: act.map(a => (a.querySelector('.ln-gate') || {}).innerText || ''),
              rowsA: act[0] ? rows(act[0]) : -1, rowsB: act[1] ? rows(act[1]) : -1,
              more: (f('+') || {}).open, parked: (f('Parked') || {}).open, dead: (f('Dead ends') || {}).open, loose: (f('Not on a line') || {}).open, sum: (f('Full summary') || {}).open, src: (f('Sources') || {}).open,
              hasParkedText: t.indexOf('LINES-FIXTURE parked task') >= 0 && vis([...c.querySelectorAll('.rel-row')].find(e => e.innerText.indexOf('parked task') >= 0) || document.body) && !!(f('Parked') || {}).open,
              plainSources: [...c.children].some(e => e.tagName === 'DIV' && e.classList.contains('src')), chip: (c.querySelector('summary .tag') || {}).innerText || '',
              waitVisible: t.indexOf('LINES-FIXTURE waiting task') >= 0, long: t.indexOf('Sentence 8 of a long research summary') >= 0 && !(f('Full summary') || {}).open && !vis([...c.querySelectorAll('.s.full')][0] || document.body) ,
              hs: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1}; }""")
        tag = "lines/%s" % vp
        rec("%s: the current bet is shown and two active lines carry their gate" % tag, r["bet"] == "Skill uptake on a local 27B model" and r["nAct"] == 2 and all(g.startswith("GATE") or g.upper().startswith("GATE") for g in r["gate"]), r)
        rec("%s: an active line shows at most 3 tasks plus the waiting one; the rest is folded" % tag, r["rowsA"] == 4 and r["more"] is False and r["rowsB"] == 1, r)
        rec("%s: parked, dead, loose tasks, the long summary and the sources are folded by default" % tag, r["parked"] is False and r["dead"] is False and r["loose"] is False and r["sum"] is False and r["src"] is False and not r["plainSources"], r)
        rec("%s: the deadline chip counts days" % tag, "days" in r["chip"], r["chip"])
        rec("%s: no horizontal scroll and no page errors" % tag, not r["hs"] and not st["errors"] and not st["bad_requests"], (st["errors"][:2], st["bad_requests"][:2]))
        ctx.close()


def overview_dedupe_checks(browser, base, mtoken):
    """The overview shows one thing once: identical events merge, a repeated title collapses to one row with its count."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(call(base, "/api/work")[1]["tz"]); d0 = datetime.now(tz).date()
    at = lambda days, hh, mm: datetime(d0.year, d0.month, d0.day, hh, mm, tzinfo=tz).replace(tzinfo=None).__add__(timedelta(days=days)).replace(tzinfo=tz).isoformat()
    ev = [{"id": "dd-c%d" % i, "title": "DEDUPE-FIXTURE class", "start": at(i, 0, 30), "end": at(i, 1, 15), "status": "confirmed"} for i in (2, 3, 4)]
    ev += [{"id": "dd-t1", "title": "DEDUPE-FIXTURE twice", "start": at(2, 0, 20), "end": at(2, 0, 25), "status": "confirmed"},
           {"id": "dd-t2", "title": "DEDUPE-FIXTURE twice", "start": at(2, 0, 20), "end": at(2, 0, 25), "status": "confirmed"}]
    rec("overview: events publish for the dedupe check", call(base, "/api/update", "POST", {"schedule": ev}, mtoken)[0] == 200)
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, service_workers="block"); pg = ctx.new_page()
    pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(1800)
    r = pg.evaluate("""() => { const t = document.getElementById('over-main').innerText, n = s => t.split(s).length - 1, wk = document.getElementById('p-week').innerText;
        return {twice: n('DEDUPE-FIXTURE twice'), cls: n('DEDUPE-FIXTURE class'), x3: /DEDUPE-FIXTURE class[^]{0,60}\u00d73/.test(wk), projects: !!document.getElementById('p-projects'),
                week_in_right: !!document.querySelector('.col:last-child #p-week'), over: document.documentElement.scrollHeight > innerHeight + 1}; }""")
    rec("overview: two identical events (same title, same start) are shown once", r["twice"] == 1, r)
    rec("overview: a title that repeats collapses into one row with its count", r["cls"] == 1 and r["x3"], r)
    rec("overview: the Projects panel is gone and Later this week sits in the right column", not r["projects"] and r["week_in_right"], r)
    rec("overview: the page still fits the screen", not r["over"], r)
    ctx.close()


def health_checks(browser, base, mtoken):
    """What the server notices by arithmetic (failed or missed automations, overlapping events) reaches the wall and the dashboard without breaking the header."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(call(base, "/api/work")[1]["tz"]); d0 = datetime.now(tz).date()
    at = lambda days, hh, mm: (datetime(d0.year, d0.month, d0.day, hh, mm) + timedelta(days=days)).replace(tzinfo=tz).isoformat()
    ago = lambda **k: (datetime.now(tz) - timedelta(**k)).isoformat(timespec="seconds")
    up = call(base, "/api/update", "POST", {
        "automations": [{"id": "hc-fail", "name": "HEALTH-FIXTURE failing job", "kind": "daily", "status": "failed"},
                        {"id": "hc-miss", "name": "HEALTH-FIXTURE silent job", "kind": "daily", "status": "ok", "last_run": ago(days=3), "next_run": ago(hours=5)},
                        {"id": "hc-ok", "name": "HEALTH-FIXTURE fine job", "kind": "daily", "status": "ok", "last_run": ago(hours=20), "next_run": ago(minutes=-240)},
                        {"id": "hc-old", "name": "HEALTH-FIXTURE finished reminder", "kind": "once", "status": "paused", "next_run": ago(days=3)}],
        "schedule": [{"id": "hc-e1", "title": "HEALTH-FIXTURE first", "start": at(5, 12, 0), "end": at(5, 13, 0), "status": "confirmed"},
                     {"id": "hc-e2", "title": "HEALTH-FIXTURE second", "start": at(5, 12, 30), "end": at(5, 13, 30), "status": "confirmed"},
                     {"id": "hc-e3", "title": "HEALTH-FIXTURE third", "start": at(5, 13, 0), "end": at(5, 14, 0), "status": "confirmed"}]}, mtoken)[0]
    rec("health: Muse can publish the fixtures", up == 200, up)
    hl = call(base, "/api/state")[1].get("health", {})
    ids = {a["id"]: a["problem"] for a in hl.get("automations", [])}
    rec("health: a failed job and a job that missed its run are listed; a fine job and a finished reminder are not", ids.get("hc-fail") == "failed" and ids.get("hc-miss") == "missed" and "hc-ok" not in ids and "hc-old" not in ids, ids)
    pairs = {frozenset((c["a"], c["b"])) for c in hl.get("clashes", [])}
    rec("health: overlapping events clash, back-to-back ones do not", frozenset(("hc-e1", "hc-e2")) in pairs and frozenset(("hc-e1", "hc-e3")) not in pairs and frozenset(("hc-e2", "hc-e3")) in pairs, sorted(map(sorted, pairs))[:4])
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, service_workers="block"); pg = ctx.new_page()
    pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(1800)
    r = pg.evaluate("""() => { const c = document.getElementById('counts'), p = document.getElementById('pulse').getBoundingClientRect(), h = document.querySelector('header');
        return {txt: c.innerText, pulseRight: Math.round(p.right), w: innerWidth, hdrOver: h.scrollWidth > h.clientWidth + 1}; }""")
    rec("health/wall: the header counts the jobs to check and the clashes", "to check" in r["txt"] and "clash" in r["txt"], r)
    rec("health/wall: the header still fits (the Muse status is not cut off at the edge)", r["pulseRight"] <= r["w"] and not r["hdrOver"], r)
    ctx.close()
    ctx, pg, st = open_page(browser, "desktop", base, None, [])
    pg.wait_for_timeout(600)
    r2 = pg.evaluate("""() => ({warn: document.querySelectorAll('.chip2.warn').length, sys: document.body.textContent.indexOf('need a look') >= 0 || document.body.textContent.indexOf('needs a look') >= 0})""")
    rec("health/dashboard: the timeline marks clashing events and the system status names the jobs to check", r2["warn"] > 0 and r2["sys"], r2)
    rec("health/dashboard: no page errors", not st["errors"] and not st["bad_requests"], (st["errors"][:2], st["bad_requests"][:2]))
    ctx.close()


def compute_checks(browser, base):
    """The COMPUTE panel on the wall: hidden until the probe has reported (and on a backend that has no such field), shows the GPU, the job and the disks, marks a stale reading,
    hints at a stalled job, colours a full disk, and never overlaps or clips the panels around it. The reading is injected into /api/state in the browser, so this does not depend on the backend version."""
    import json as _j
    GPU = {"name": "RTX 5060 Ti", "util_pct": 71, "mem_used_mb": 11200, "mem_total_mb": 16311, "temp_c": 54}
    DISKS = [{"mount": "/", "used_pct": 77, "free_gb": 213}, {"mount": "/data", "used_pct": 51, "free_gb": 429}]
    JOB = [{"name": "python", "label": "analysis/sw_baseline_eval", "gpu_mem_mb": 10900, "running_min": 192}]
    HOST = {"load1": 3.2, "cpus": 16, "mem_avail_gb": 24.5, "mem_total_gb": 31.3, "cpu_pct": 23}
    base_c = {"status": "ok", "age_seconds": 30, "gpu": GPU, "jobs": JOB, "gpu_idle_min": 0, "disks": DISKS, "host": HOST, "possibly_stalled": False, "disks_over": [], "disks_warn": []}

    def shoot(compute):
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, service_workers="block"); pg = ctx.new_page()
        errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
        def handler(route):
            r = route.fetch(); body = _j.loads(r.body()); body["wall"] = {"mode": "overview"}
            if compute is None: body.pop("compute", None)
            else: body["compute"] = compute
            route.fulfill(response=r, body=_j.dumps(body), headers=dict(r.headers, **{"content-type": "application/json"}))
        pg.route("**/api/state*", handler)
        pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(1800)
        r = pg.evaluate("""() => { const q = id => document.getElementById(id), c = q('p-compute'), vis = !c.hidden && getComputedStyle(c).display !== 'none';
            const box = e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
            const hit = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
            const others = ['p-waiting', 'p-week', 'p-papers'].map(i => q(i)).filter(e => e && getComputedStyle(e).display !== 'none');
            const rowsClipped = [...document.querySelectorAll('.panel:not([hidden]) .rows')].filter(e => e.scrollHeight > e.clientHeight + 1).length;
            const dk = [...c.querySelectorAll('.dk')].map(e => ({t: e.textContent, over: e.classList.contains('over'), warn: e.classList.contains('warn'), col: getComputedStyle(e.querySelector('b')).color}));
            const hdr = document.querySelector('header'), h2 = c.querySelector('h2'), hd = c.querySelector('.hd');
            const hdWrapped = hd ? hd.getBoundingClientRect().bottom > h2.getBoundingClientRect().bottom + 4 : false;
            return {vis, hdWrapped, text: c.innerText, stale: c.classList.contains('stale'), dk, rowsClipped, hdrOver: hdr.scrollWidth > hdr.clientWidth + 1, pageOver: document.documentElement.scrollHeight > innerHeight + 1,
                    overlap: vis ? others.some(e => hit(box(c), box(e))) : false, bottom: Math.round(box(c)[3]), right: Math.round(box(c)[2]), w: innerWidth, h: innerHeight}; }""")
        r["errors"] = errors; ctx.close(); return r

    a = shoot(base_c)
    rec("compute: shown once the probe has reported, with the GPU, the job and both disks", a["vis"] and "71%" in a["text"] and "analysis/sw_baseline_eval" in a["text"] and "10.9 / 15.9 GiB" in a["text"] and "77%" in a["text"] and "51%" in a["text"], a["text"][:160])
    rec("compute: it does not overlap the panels beside it, nothing is clipped, nothing leaves the screen, the header still fits",
        not a["overlap"] and a["rowsClipped"] == 0 and a["bottom"] <= a["h"] and a["right"] <= a["w"] and not a["hdrOver"] and not a["pageOver"], {k: a[k] for k in ("overlap", "rowsClipped", "bottom", "hdrOver", "pageOver")})
    rec("compute: no page errors", not a["errors"], a["errors"][:2])
    rec("compute: CPU, RAM and both disks sit on the title line (23 % CPU, 22 % RAM here) without wrapping it", "CPU" in a["text"] and "23%" in a["text"] and "RAM" in a["text"] and "22%" in a["text"] and not a["hdWrapped"], a["text"][:120])
    rec("compute: an older backend or a first reading without CPU/RAM still draws the panel, only without those chips",
        (lambda r: r["vis"] and "CPU" not in r["text"] and "RAM" not in r["text"] and "GPU" in r["text"] and not r["hdWrapped"])(shoot(dict(base_c, host={"load1": 1.0, "cpus": 16, "mem_avail_gb": 24.5}))), "no host extras")
    rec("compute: disks below 85 % carry no warning colour", all(not d["over"] and not d["warn"] for d in a["dk"]), a["dk"])

    for label, c in (("never", {"status": "never"}), ("an older backend without the field", None)):
        n = shoot(c)
        rec("compute: hidden for %s, and the rest of the wall is unclipped" % label, not n["vis"] and n["rowsClipped"] == 0, {k: n[k] for k in ("vis", "rowsClipped")})

    st = shoot(dict(base_c, status="stale", age_seconds=840))
    rec("compute: an old reading says how old it is and is greyed, never shown as current; its CPU/RAM/disk numbers are not repeated",
        st["vis"] and st["stale"] and "no reading for 14m" in st["text"] and "CPU" not in st["text"] and "RAM" not in st["text"] and not st["hdWrapped"], st["text"][:140])
    hot = shoot(dict(base_c, host=dict(HOST, cpu_pct=97, mem_avail_gb=1.5)))
    cpu_c = [x for x in hot["dk"] if x["t"].startswith("CPU")]; ram_c = [x for x in hot["dk"] if x["t"].startswith("RAM")]
    rec("compute: CPU at 97 % and RAM at 95 % turn red, and the title line still does not wrap", cpu_c and ram_c and cpu_c[0]["over"] and ram_c[0]["over"] and not hot["hdWrapped"], hot["dk"])

    sk = shoot(dict(base_c, possibly_stalled=True, gpu_idle_min=34, gpu=dict(GPU, util_pct=0), disks=[{"mount": "/", "used_pct": 92, "free_gb": 60}, {"mount": "/data", "used_pct": 86, "free_gb": 100}], disks_over=["/"], disks_warn=["/data"]))
    over = [x for x in sk["dk"] if x["over"]]; warn = [x for x in sk["dk"] if x["warn"]]
    rec("compute: a job on an idle GPU is flagged as possibly stalled (a hint, in words)", "GPU idle 34m" in sk["text"] and "may be stalled" in sk["text"], sk["text"][:160])
    rec("compute: a disk at 90 % is red, one at 85 % amber, and the two colours differ", len(over) == 1 and len(warn) == 1 and over[0]["t"].endswith("92%") and warn[0]["t"].endswith("86%") and over[0]["col"] != warn[0]["col"], sk["dk"])
    rec("compute: the stalled-job line does not push the panel into its neighbours", not sk["overlap"] and sk["rowsClipped"] == 0 and sk["bottom"] <= sk["h"], {k: sk[k] for k in ("overlap", "rowsClipped", "bottom")})

    nj = shoot(dict(base_c, jobs=[], gpu=dict(GPU, util_pct=0, mem_used_mb=10)))
    rec("compute: with no job the panel says so", "No job on the GPU" in nj["text"], nj["text"][:120])
    many = shoot(dict(base_c, jobs=JOB * 3))
    rec("compute: several jobs show the biggest and count the rest", "+2 more on the GPU" in many["text"], many["text"][:140])


def lectures_checks(browser, base):
    """The Lectures reader: a tab, the reader loaded only when the view is opened, courses and classes, Markdown in summaries, transcript text that can never run or change the page,
    in-page search, a phone-width layout without sideways scrolling, and a token dialog instead of an error when this device has no token. The API is faked in the browser."""
    import json as _j
    XSS = 'Injected: <img src=x onerror="window.__x=1"> <script>window.__x=2</script> **not bold** [a](javascript:alert(1))'
    LONG = ("Today we start with the knapsack problem. " * 6) + "\n\n" + ("Next, the ski rental problem and competitive analysis. " * 10)
    OV = {"courses": [{"label": "LECTURES-FIXTURE Algorithm", "sessions": [
              {"id": "t-aaa", "name": "recording_5.txt", "session_date": "2026-11-05", "kind": "class", "recorded_at": "2026-11-05T12:23:31-05:00", "basis": "transcript_file", "chars": 41877, "parts": 1, "summary": "Topological sort and max flow."},
              {"id": "t-bbb", "name": "recording_2.txt", "session_date": "2026-10-29", "kind": "class", "recorded_at": "2026-10-29T11:44:43-04:00", "basis": "transcript_file", "chars": 31772, "parts": 2, "summary": "Dijkstra and ski rental."}]}],
          "unfiled": [{"id": "t-ddd", "name": "recording_9.txt", "recorded_at": "2026-11-05T21:00:00-05:00", "chars": 5200}]}
    DET = {"id": "t-bbb", "name": "recording_2.txt", "label": "LECTURES-FIXTURE Algorithm", "session_date": "2026-10-29", "kind": "class", "recorded_at": "2026-10-29T11:44:43-04:00", "basis": "transcript_file", "chars": 31772,
           "summary": "## Topics\n\n- **Dijkstra** and paths\n- `ski rental`\n\n| Topic | Minutes |\n|---|---|\n| Dijkstra | 30 |\n\n[notes](https://example.com/n) " + XSS,
           "parts": [{"id": "t-bbb", "name": "recording_2.txt", "recorded_at": "2026-10-29T11:44:43-04:00", "chars": 19702, "text": LONG}, {"id": "t-b2", "name": "recording_3.txt", "recorded_at": "2026-10-29T12:16:03-04:00", "chars": 12070, "text": XSS + "\n\nPart two: ski rental again."}]}

    def page(hash_, width=1100, height=900, token=True, status=200):
        ctx = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
        if token: ctx.add_init_script("try{localStorage.setItem('muse-human-token','fake-human-token-0123456789')}catch(e){}")
        ctx.add_init_script("window.addEventListener('unhandledrejection', function (e) { window.__rej = String((e.reason && (e.reason.stack || e.reason)) || 'rejected'); });")
        pg = ctx.new_page(); errors, reqs = [], []
        pg.on("pageerror", lambda e: errors.append(str(e))); pg.on("request", lambda r: reqs.append(r.url))
        def handler(route):
            if status != 200: route.fulfill(status=status, content_type="application/json", body="{}"); return
            body = OV if route.request.url.rstrip("/").endswith("/api/lectures") else DET
            route.fulfill(status=200, content_type="application/json", body=_j.dumps(body))
        pg.route(re.compile(r".*/api/lectures(/[^?]*)?(\?.*)?$"), handler)
        pg.goto(base + "/#" + hash_, wait_until="load"); pg.wait_for_timeout(1500)
        return ctx, pg, errors, reqs

    ctx, pg, errors, reqs = page("home")
    rec("lectures: the tab exists, and nothing about lectures is requested until it is opened", pg.evaluate("() => !!document.querySelector('#nav a[data-view=lectures]')") and not any("/_ui/lectures.js" in u or "/api/lectures" in u for u in reqs), [u for u in reqs if "lectures" in u][:3])
    ctx.close()

    ctx, pg, errors, reqs = page("lectures")
    r = pg.evaluate("""() => ({cur: document.querySelector('#nav a[aria-current=page]').textContent, text: document.getElementById('lectures-body').innerText,
        rows: document.querySelectorAll('#lectures-body .lec-row').length, over: document.documentElement.scrollWidth > innerWidth + 1})""")
    rec("lectures: the list shows the course, its classes newest first, and what is waiting to be filed", r["cur"] == "Lectures" and "LECTURES-FIXTURE Algorithm" in r["text"] and r["rows"] == 3 and r["text"].index("2026-11-05") < r["text"].index("2026-10-29") and "Waiting to be filed" in r["text"], r)
    rec("lectures: the list page has no page errors and does not scroll sideways", not errors and not r["over"], errors[:2])
    pg.click("#lectures-body .lec-row >> nth=1")
    try:
        pg.wait_for_selector("#lectures-body .lec-text", timeout=10000)
    except Exception:
        rec("lectures: a class opens as a reader", False, {"body": pg.inner_text("#lectures-body")[:300], "hash": pg.evaluate("() => location.hash"), "errors": errors[:3], "rejected": pg.evaluate("() => window.__rej || null"), "dialog": pg.evaluate("() => !!document.querySelector('#muse-actions-root .ma-box')"), "reqs": [u for u in reqs if "lectures" in u][-4:]})
        ctx.close(); return
    pg.wait_for_timeout(300)
    d = pg.evaluate("""() => { const b = document.getElementById('lectures-body');
        return {hash: location.hash, title: b.querySelector('.lec-title') && b.querySelector('.lec-title').textContent, strong: b.querySelectorAll('.lec-md strong').length, code: b.querySelectorAll('.lec-md code').length,
                table: b.querySelectorAll('.lec-md table td').length, li: b.querySelectorAll('.lec-md li').length, parts: [...b.querySelectorAll('.lec-h')].map(e => e.textContent),
                badEl: b.querySelectorAll('img, script, iframe, style, [onerror]').length, xss: typeof window.__x, jsLink: b.querySelectorAll('a[href^="javascript"]').length,
                okLink: b.querySelectorAll('a[href^="https://example.com"]').length, literal: b.innerText.indexOf('<img src=x onerror') >= 0 && b.innerText.indexOf('<script>window.__x=2</script>') >= 0}; }""")
    rec("lectures: a class opens as a reader with the title, the Markdown summary (list, bold, code, table) and each part in order",
        d["hash"].startswith("#lecture=") and "LECTURES-FIXTURE Algorithm" in (d["title"] or "") and d["strong"] >= 1 and d["code"] >= 1 and d["table"] >= 1 and d["li"] >= 2 and len(d["parts"]) == 3 and d["parts"][1].startswith("Part 1 of 2"), d)
    rec("lectures: text inside a summary or transcript can never run or add elements (no img/script/iframe, no javascript: link) and shows as plain text", d["badEl"] == 0 and d["xss"] == "undefined" and d["jsLink"] == 0 and d["okLink"] == 1 and d["literal"], d)
    pg.fill(".lec-input", "ski rental"); pg.wait_for_timeout(500)
    s1 = pg.evaluate("() => ({marks: document.querySelectorAll('.lec-text mark').length, hits: document.querySelector('.lec-hits').textContent, cur: document.querySelectorAll('.lec-text mark.cur').length})")
    pg.press(".lec-input", "Enter"); pg.wait_for_timeout(200)
    s2 = pg.evaluate("() => document.querySelector('.lec-hits').textContent")
    rec("lectures: search finds every match across the parts, marks the current one and Enter moves to the next", s1["marks"] == 11 and s1["hits"].startswith("1 / 11") and s1["cur"] == 1 and s2.startswith("2 / 11"), (s1, s2))
    rec("lectures: no page errors while reading", not errors, errors[:2])
    pg.click(".lec-back"); pg.wait_for_selector("#lectures-body .lec-row", timeout=10000)
    rec("lectures: the back link returns to the list", pg.evaluate("() => document.querySelectorAll('#lectures-body .lec-row').length") == 3)
    ctx.close()

    ctx, pg, errors, reqs = page("lecture=t-bbb", width=390, height=844)
    pg.wait_for_selector("#lectures-body .lec-text", timeout=10000)
    m = pg.evaluate("() => ({over: document.documentElement.scrollWidth > innerWidth + 1, find: !!document.querySelector('.lec-input'), text: document.querySelectorAll('.lec-text p').length})")
    rec("lectures: at phone width the reader does not scroll sideways", not m["over"] and m["find"] and m["text"] > 0 and not errors, (m, errors[:2]))
    ctx.close()

    ctx, pg, errors, reqs = page("lectures", token=False)
    pg.click(".lec-btn"); pg.wait_for_timeout(500)
    rec("lectures: a device without the token is asked for it (a dialog), not shown an error", pg.evaluate("() => !!document.querySelector('#muse-actions-root .ma-box')") and not errors, errors[:2])
    ctx.close()

    ctx, pg, errors, reqs = page("lectures", status=401)
    rec("lectures: a rejected token is forgotten and asked for again", pg.evaluate("() => localStorage.getItem('muse-human-token')") is None and pg.evaluate("() => !!document.querySelector('#muse-actions-root .ma-box')"), errors[:2])
    ctx.close()


def wall_checks(browser, base, mtoken, htoken, out):
    now = datetime.now(timezone.utc); iso = lambda d: d.isoformat(timespec="seconds")
    state = lambda: call(base, "/api/state")[1]
    long_title = "WALL-FIXTURE LoRA Balance and self-evolving agents: a data-mixing validation study"
    summary = "\n\n".join("Paragraph %d of the plan: the method, the baselines and what the ablation has to show before the abstract can be written." % i for i in range(1, 15))
    s_up, _ = call(base, "/api/update", "POST", {
        "threads": [{"id": "wl-dense", "title": long_title, "area": "research", "status": "active", "stage": "Drafting", "stages": ["Scoping", "Drafting", "Experiments", "Writing", "Submitted"], "summary": summary, "next_step": "Write the problem formulation"},
                    {"id": "wl-sparse", "title": "WALL-FIXTURE Sparse thread", "area": "life", "status": "active"},
                    {"id": "wl-ns", "title": "WALL-FIXTURE Next step only", "area": "career", "status": "active", "next_step": "Call the lab to confirm the slot (they close at 17:00; ask for Friday); then email the draft; then book the room"}],
        "projects": [{"id": "wl-p", "name": "WALL-FIXTURE project", "thread": "wl-dense", "status": "active", "blockers": "Waiting for the ablation numbers from the cluster queue"}],
        "queue": [{"id": "wl-q1", "title": "WALL-FIXTURE write the problem formulation", "thread": "wl-dense", "priority": "p1", "status": "active", "note": "Start with the loss definition; keep it to one page"},
                  {"id": "wl-q2", "title": "WALL-FIXTURE run baseline B", "thread": "wl-dense", "status": "todo"},
                  {"id": "wl-q3", "title": "WALL-FIXTURE ablation table", "thread": "wl-dense", "status": "blocked"},
                  {"id": "wl-q4", "title": "WALL-FIXTURE reviewer reply", "thread": "wl-dense", "status": "waiting", "note": "asked on Monday"}] +
                 [{"id": "wl-qx%d" % i, "title": "WALL-FIXTURE filler task %d" % i, "thread": "wl-dense", "status": "todo"} for i in range(5)],
        "journal": [{"message": "WALL-FIXTURE decided: two baselines only (LoRA-merge and replay)", "kind": "decision", "thread": "wl-dense"},
                    {"message": "WALL-FIXTURE decided: three benchmarks, no human evaluation", "kind": "decision", "thread": "wl-dense"},
                    {"message": "WALL-FIXTURE decided: target the January cycle, not a workshop", "kind": "decision", "thread": "wl-dense"},
                    {"message": "WALL-FIXTURE decided: drop the fourth benchmark", "kind": "decision", "thread": "wl-dense"},
                    {"message": "WALL-FIXTURE outlined the baselines; the ablation table is still empty", "kind": "note", "thread": "wl-dense"},
                    {"message": "WALL-FIXTURE Call the lab to confirm the slot (they close at 17:00; ask for Friday)", "kind": "note", "thread": "wl-ns"},
                    {"message": "\u770b\u677f Week view refreshed (WALL-FIXTURE housekeeping)", "kind": "observed", "thread": "wl-ns"}],
        "inbox": [{"id": "wl-in", "title": "WALL-FIXTURE which baseline set", "kind": "decision", "status": "open", "options": ["Set A", "Set B"], "thread": "wl-dense"},
                  {"id": "wl-alert", "title": "WALL-FIXTURE secret alert title", "kind": "alert", "status": "open", "sensitive": True}],
        "schedule": [{"id": "wl-ev", "title": "WALL-FIXTURE lab meeting", "start": iso(now + timedelta(minutes=10)), "end": iso(now + timedelta(minutes=70)), "status": "confirmed"}],
        "deadlines": [{"id": "wl-dx", "title": "WALL-FIXTURE unrelated deadline", "due": iso(now + timedelta(hours=2)), "status": "open"}],
        "focus": {"title": "WALL-FIXTURE Method design", "reason": "Lock the method so the ablations can run against a fixed design.", "project": "wl-dense", "task": "wl-q2"}}, mtoken)
    rec("wall: fixture data accepted", s_up == 200)
    call(base, "/api/action", "POST", {"type": "choose", "section": "inbox", "id": "wl-in", "params": {"option": "Set B"}}, htoken)
    before = state(); focus0 = before["focus"]; thread0 = [t for t in before["threads"] if t["id"] == "wl-dense"][0]
    click = {"type": "wall_show", "section": "threads", "id": "wl-dense"}
    rec("wall: only the human token can set it by click", call(base, "/api/action", "POST", click)[0] == 401 and call(base, "/api/action", "POST", click, mtoken)[0] == 401)
    s_click, _ = call(base, "/api/action", "POST", click, htoken); st = state()
    rec("wall: a click sets it at once and is not a request to Muse", s_click == 200 and st["wall"]["mode"] == "focus" and st["wall"]["thread"] == "wl-dense" and st["unseen_actions"] == before["unseen_actions"], st["wall"])
    rec("wall: choosing what to show changes no commitment (the recommended focus and the thread are untouched)",
        st["focus"] == focus0 and [t for t in st["threads"] if t["id"] == "wl-dense"][0] == thread0)
    JS = """() => { const q = id => document.getElementById(id); const t = id => (q(id) ? q(id).innerText : ''); const vis = id => { const e = q(id); return !!e && !e.hidden && getComputedStyle(e).display !== 'none'; };
      const r = id => { const b = q(id).getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.right), Math.round(b.bottom)]; };
      return {focusShown: vis('focus-main'), overHidden: q('over-main').hidden, headerShown: getComputedStyle(document.querySelector('header')).display !== 'none',
        title: t('f-title'), sub: vis('f-sub') ? t('f-sub') : null, lead: vis('f-lead') ? t('f-lead') : null, nowShown: vis('f-now'), act: t('f-act'), why: t('f-why'), nowKind: q('f-now').getAttribute('data-kind'), nowLabel: (q('f-now').querySelector('.lab span') || {}).innerText || '', nowRef: q('f-now').getAttribute('data-ref'),
        side: t('f-side'), sideKids: q('f-side').children.length, sideOver: q('f-side').scrollHeight > q('f-side').clientHeight + 1, heroOver: q('f-hero').scrollHeight > q('f-hero').clientHeight + 1,
        resume: vis('f-resume') ? t('f-resume') : null, auto: vis('f-auto') ? t('f-auto') : null, proposed: vis('proposed') ? t('proposed') : null, overShown: !q('over-main').hidden, stage: q('f-stage').textContent, chkCount: (document.querySelector('#f-side .chk-count') || {}).innerText || '',
        chk: [...document.querySelectorAll('#f-side .chk-row:not(.chk-more)')].map(e => ({cls: e.className, txt: e.innerText})), urgent: vis('f-urgent') ? t('f-urgent') : null, calm: t('f-calm'), decItems: [...document.querySelectorAll('#f-side .dec li')].map(e => e.innerText),
        sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight, iw: innerWidth, ih: innerHeight, nowBox: vis('f-now') ? r('f-now') : null, footBox: r('f-calm'), sideBox: r('f-side'), all: q('focus-main').innerText}; }"""
    def monitor(w, hgt, tag, shot=None):
        ctx = browser.new_context(viewport={"width": w, "height": hgt}, service_workers="block"); pg = ctx.new_page()
        errs, methods = [], []; origin = re.match(r"https?://[^/]+", base).group(0)
        pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("request", lambda r: methods.append(r.method) if r.url.startswith(origin) else None)
        pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(2500)
        r = pg.evaluate(JS)
        if shot: os.makedirs(out, exist_ok=True); pg.screenshot(path=os.path.join(out, shot))
        ctx.close(); return r, errs, methods
    for w, hgt in ((1920, 1080), (1366, 768)):
        r, errs, methods = monitor(w, hgt, "dense", "monitor-focus-dense-%d.png" % w if w == 1920 else None)
        tag = "wall/dense/%dx%d" % (w, hgt)
        rec("%s: the whole screen is the thread; global counts are gone" % tag, r["focusShown"] and r["overHidden"] and not r["headerShown"], r["all"][:80])
        rec("%s: the hero is the stable thread name and the changing focus is the subtitle under it" % tag, r["title"] == long_title and r["sub"] == "WALL-FIXTURE Method design" and r["lead"] and "Lock the method" in r["lead"], (r["title"][:60], r["sub"]))
        rec("%s: one primary action, from the linked task (an entry point, nothing is started)" % tag, r["nowShown"] and r["act"] == "WALL-FIXTURE run baseline B" and r["nowKind"] == "task" and r["nowRef"] == "queue:wl-q2", (r["act"], r["nowRef"]))
        rec("%s: decisions show who decided and when; blockers are shown as recorded" % tag,
            1 <= len(r["decItems"]) <= 2 and all(re.search(r"[A-Z][a-z]{2} \d+ . (Muse|you)", d) for d in r["decItems"]) and any("Set B" in d and "you" in d for d in r["decItems"]) and "Waiting for the ablation numbers from the cluster queue" in r["side"], r["decItems"])
        rec("%s: the stages show as a stepper: where it stands and what comes next" % tag, "Drafting" in r["stage"] and re.search(r"stage 2 of 5", r["stage"], re.I) and "Experiments" in r["stage"], r["stage"])
        cur = [c for c in r["chk"] if " cur" in c["cls"]]
        rec("%s: the right side is one checklist with a count, exactly one current step (the linked task), and waiting/blocked steps marked" % tag,
            re.match(r"^\d+ of \d+ done$", r["chkCount"]) is not None and len(cur) == 1 and "run baseline B" in cur[0]["txt"]
            and any("wait" in c["cls"] and "waiting" in c["txt"] for c in r["chk"]) and any("block" in c["cls"] and "blocked" in c["txt"] for c in r["chk"]), (r["chkCount"], [c["txt"][:40] for c in r["chk"]][:6]))
        rec("%s: nothing is invented (no estimates, materials or impact claims)" % tag, not re.search(r"Material|about \d+ ?min|unblocks|blocks §|undefined|null", r["all"]), r["all"][:200])
        rec("%s: an unrelated event about to start may break in, and says so" % tag, r["urgent"] and "lab meeting" in r["urgent"].lower() and "Nothing urgent" not in r["calm"], (r["urgent"], r["calm"]))
        rec("%s: the alert pill and the calm status never appear together" % tag, bool(r["urgent"]) != ("Nothing urgent" in r["calm"]), (r["urgent"], r["calm"]))
        rec("%s: dense content fits: no scrolling, nothing cut in half, nothing overlaps" % tag, r["sw"] <= r["iw"] and r["sh"] <= r["ih"] and not r["sideOver"] and not r["heroOver"] and r["nowBox"][3] < r["footBox"][1] and r["sideBox"][3] <= r["ih"], (r["nowBox"], r["footBox"], r["sideBox"]))
        rec("%s: read-only, only GET requests, no console errors" % tag, all(m == "GET" for m in methods) and not errs, errs[:2])
    # what the human picks beats what Muse recommends
    call(base, "/api/action", "POST", {"type": "wall_show", "section": "threads", "id": "wl-dense", "params": {"task": "wl-q1"}}, htoken)
    r, errs, methods = monitor(1920, 1080, "picked")
    rec("wall: a task the human picked beats Muse's recommended one, and its recorded priority, plan and note are shown", r["act"] == "WALL-FIXTURE write the problem formulation" and "P1" in r["why"] and "Start with the loss definition" in r["why"], (r["act"], r["why"]))
    # a thread with only a recorded next step: shown as what it is, not as an instruction
    call(base, "/api/action", "POST", {"type": "wall_show", "section": "threads", "id": "wl-ns"}, htoken)
    r, errs, methods = monitor(1920, 1080, "nextstep")
    rec("wall: a recorded next step is labelled 'Next step', not 'Do this now'", r["nowShown"] and r["act"] == "Call the lab to confirm the slot (they close at 17:00; ask for Friday)" and "then email the draft" in r["why"] and r["nowKind"] == "next_step" and "next step" in r["nowLabel"].lower() and "do this" not in r["nowLabel"].lower(), (r["act"], r["nowLabel"]))
    rec("wall: 'where you left off' skips Muse's housekeeping notes and never just repeats what is on screen", r["resume"] is None, r["resume"])
    # sparse thread: only the name exists, so only the name is shown
    st_q = state(); t_now = time.time()                       # clear what could count as urgent, so the calm status can be tested honestly
    quiet = {k: v for k, v in (("schedule", [{"id": e["id"], "delete": True} for e in st_q["schedule"] if e.get("when_ts") and -300 < e["when_ts"] - t_now < 900]),
                               ("deadlines", [{"id": d["id"], "delete": True} for d in st_q["deadlines"] if d.get("status") == "open" and d.get("when_ts") and 0 < d["when_ts"] - t_now < 3 * 3600])) if v}
    if quiet: call(base, "/api/update", "POST", quiet, mtoken)
    call(base, "/api/action", "POST", {"type": "wall_show", "section": "threads", "id": "wl-dense"}, htoken)
    r, errs, methods = monitor(1920, 1080, "sensitive")
    rec("wall: an open sensitive alert may interrupt, but its words never appear on the wall", (r["urgent"] or "").startswith("An alert needs you") and "secret alert title" not in r["all"], (r["urgent"],))
    for i in st_q["inbox"]:
        if i.get("kind") == "alert" and i.get("status") in (None, "open"): call(base, "/api/action", "POST", {"type": "ack", "section": "inbox", "id": i["id"], "sensitive_ack": True}, htoken)
    call(base, "/api/action", "POST", {"type": "wall_show", "section": "threads", "id": "wl-sparse"}, htoken)
    for w, hgt in ((1920, 1080), (1366, 768)):
        r, errs, methods = monitor(w, hgt, "sparse", "monitor-focus-sparse-%d.png" % w if w == 1920 else None)
        tag = "wall/sparse/%dx%d" % (w, hgt)
        rec("%s: a thread with only a name shows only the name (no subtitle, action, side, notes)" % tag,
            r["title"] == "WALL-FIXTURE Sparse thread" and r["sub"] is None and r["lead"] is None and not r["nowShown"] and r["sideKids"] == 0 and r["resume"] is None and not re.search(r"undefined|null", r["all"]), r["all"][:160])
        rec("%s: the status is honest and calm when nothing is urgent, and it fits" % tag, "Nothing urgent elsewhere" in r["calm"] and r["urgent"] is None and r["sw"] <= r["iw"] and r["sh"] <= r["ih"], r["calm"])
    # the dashboard shows what is on the wall and a real click takes it back
    posts = []; ctx, pg, st2 = open_page(browser, "desktop", base, htoken, posts)
    pg.wait_for_timeout(1500)
    r = pg.evaluate("""() => { const c = document.getElementById('wall-chip'); return {shown: !c.hidden, txt: c.innerText, btn: !!c.querySelector('[data-act=wall_clear]')}; }""")
    rec("wall/dashboard: the header says what is on the wall, with a way back", r["shown"] and "WALL-FIXTURE Sparse thread" in r["txt"] and r["btn"], r)
    pg.click("#wall-chip [data-act=wall_clear]"); pg.wait_for_timeout(2500)
    rec("wall/dashboard: a real click on 'Back to overview' clears it", state()["wall"]["mode"] == "overview" and not st2["bad_requests"], (posts[:1], st2["bad_requests"][:2]))
    pg.evaluate("location.hash='#thread=wl-dense'"); pg.wait_for_timeout(1500)
    rec("wall/dashboard: the thread card offers 'Show on wall'", pg.evaluate("!!document.querySelector('#thread-wl-dense [data-act=wall_show]')"))
    pg.click("#thread-wl-dense [data-act=wall_show]"); pg.wait_for_timeout(2500)
    rec("wall/dashboard: that button sets it", state()["wall"].get("thread") == "wl-dense")
    ctx.close()
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, service_workers="block"); pg = ctx.new_page()
    call(base, "/api/update", "POST", {"wall": {"mode": "overview"}}, mtoken)
    pg.goto(base + "/static/monitor.html", wait_until="load"); pg.wait_for_timeout(2200)
    rec("wall: back to the overview, the ambient mode is untouched", pg.evaluate("!document.getElementById('over-main').hidden && document.getElementById('focus-main').hidden && getComputedStyle(document.querySelector('header')).display !== 'none'"))
    ctx.close()
    s_m2, _ = call(base, "/api/update", "POST", {"wall": {"mode": "focus", "thread": "wl-dense"}}, mtoken)
    rec("wall: Muse can put a thread on the wall with its own token; an unknown thread is refused", s_m2 == 200 and call(base, "/api/update", "POST", {"wall": {"mode": "focus", "thread": "no-such"}}, mtoken)[0] == 422)
    call(base, "/api/update", "POST", {"wall": {"mode": "overview"}}, mtoken)
    # a confirmed commitment takes the screen by itself; a suggestion never does; what the human chose always wins
    t0 = datetime.now(timezone.utc); ev = lambda i, title, a, b, status="confirmed", thread="wl-sparse": {"id": i, "title": title, "start": iso(t0 + timedelta(minutes=a)), "end": iso(t0 + timedelta(minutes=b)), "status": status, **({"thread": thread} if thread else {})}
    call(base, "/api/update", "POST", {"schedule": [ev("wl-blk-now", "WALL-FIXTURE block now", -2, 60)]}, mtoken)
    r, errs, methods = monitor(1920, 1080, "auto")
    rec("wall/auto: a confirmed event linked to a thread takes the screen by itself, and says so", r["focusShown"] and r["title"] == "WALL-FIXTURE Sparse thread" and r["auto"] and "wall-fixture block now" in r["auto"].lower() and "now" in r["auto"].lower().split("\u00b7")[-1], (r["title"], r["auto"]))
    call(base, "/api/action", "POST", {"type": "wall_show", "section": "threads", "id": "wl-dense"}, htoken)
    r, errs, methods = monitor(1920, 1080, "manual-wins")
    rec("wall/auto: what the human chose always wins over an automatic switch", r["focusShown"] and r["title"] == long_title and r["auto"] is None, (r["title"][:40], r["auto"]))
    call(base, "/api/action", "POST", {"type": "wall_clear", "section": "threads", "id": "wl-dense"}, htoken)
    call(base, "/api/update", "POST", {"schedule": [{"id": "wl-blk-now", "delete": True}]}, mtoken)
    call(base, "/api/update", "POST", {"schedule": [
        ev("wl-blk-ended", "WALL-FIXTURE ended", -90, -30), ev("wl-blk-short", "WALL-FIXTURE short", -2, 10), ev("wl-blk-long", "WALL-FIXTURE long", -60, 240),
        ev("wl-blk-free", "WALL-FIXTURE unlinked", -2, 60, thread=None), ev("wl-blk-cancel", "WALL-FIXTURE cancelled", -2, 60, status="cancelled"),
        ev("wl-blk-tent", "WALL-FIXTURE proposed block", 60, 150, status="tentative", thread="wl-dense")]}, mtoken)
    r, errs, methods = monitor(1920, 1080, "proposed")
    rec("wall/auto: ended, too short, too long, unlinked and cancelled events never take the screen", r["overShown"] and not r["focusShown"] and r["auto"] is None, (r["overShown"], r["auto"]))
    rec("wall/auto: a suggestion (tentative block) is only shown as proposed, never acted on", bool(r["proposed"]) and "PROPOSED" in r["proposed"] and "LoRA Balance" in r["proposed"] and r["overShown"], r["proposed"])
    call(base, "/api/update", "POST", {"schedule": [{"id": i, "delete": True} for i in ("wl-blk-ended", "wl-blk-short", "wl-blk-long", "wl-blk-free", "wl-blk-cancel", "wl-blk-tent")]}, mtoken)


def long_summary_checks(browser, base, htoken):
    for vp in VIEWPORTS:
        ctx, pg, st = open_page(browser, vp, base, htoken, [])
        pg.evaluate("location.hash='#thread=fxid-th-9'"); pg.wait_for_timeout(1500)
        r = pg.evaluate("""() => { const d = document.getElementById('thread-fxid-th-9'); if (!d) return null; const b = [...d.querySelectorAll(':scope > .s')].find(e => e.textContent.includes('FIXTURE-END-MARK'));
          const hd = d.querySelector('summary .thr-sum'); const cs = getComputedStyle(b);
          return {open: d.open, clamp: cs.webkitLineClamp, ws: cs.whiteSpace, h: Math.round(b.getBoundingClientRect().height), sh: b.scrollHeight, lines: Math.round(b.getBoundingClientRect().height / parseFloat(cs.lineHeight)), hdr: hd ? getComputedStyle(hd).display : 'none'}; }""")
        tag = "long text/%s" % vp
        rec("%s: a long thread summary is shown in full, not cut to two lines" % tag, bool(r) and r["open"] and r["clamp"] == "none" and r["h"] >= r["sh"] - 2 and r["lines"] > 6, r)
        rec("%s: line breaks and paragraphs are preserved (pre-line)" % tag, bool(r) and r["ws"] == "pre-line", r)
        rec("%s: the opened card does not repeat the first sentence in its header" % tag, bool(r) and r["hdr"] == "none", r)
        pg.evaluate("document.getElementById('thread-fxid-th-9').open = false"); pg.wait_for_timeout(300)
        rec("%s: the collapsed card still shows a one-line preview" % tag, pg.evaluate("getComputedStyle(document.querySelector('#thread-fxid-th-9 summary .thr-sum')).display") != "none")
        rec("%s: no horizontal scroll with long text" % tag, not pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"))
        ctx.close()


def home_lite_checks(browser, base, mtoken, htoken):
    posts = []
    # --- old links and unknown hashes land on Home
    for old in ("#areas", "#now", "#home", "#bogus", "#matters"):
        ctx, pg, st = open_page(browser, "desktop", base, htoken, posts)
        pg.evaluate("location.hash='%s'" % old); pg.wait_for_timeout(700)
        ok = pg.is_visible("#view-home") and not pg.is_visible("#view-timeline") and pg.get_attribute("#nav a[data-view=home]", "aria-current") == "page"
        rec("compat: old link %s opens Home (no Areas page, no error)" % old, ok and not st["errors"], "; ".join(st["errors"]))
        ctx.close()
    ctx, pg, st = open_page(browser, "desktop", base, htoken, posts)
    rec("compat: navigation has no separate Areas entry", "Areas" not in pg.inner_text("#nav") and pg.inner_text("#nav").split() == ["Home", "Week", "Timeline", "Papers", "Lectures", "Log", "System"], pg.inner_text("#nav"))
    # --- every non-system thread is reachable from Home
    api_threads = [t for t in call(base, "/api/state")[1]["threads"] if t.get("area") != "system" and not t["id"].startswith("zz-")]
    dom = pg.evaluate("[...document.querySelectorAll('#matters details.thread')].map(e => e.id)")
    rec("home: All Matters gives access to every thread", all(("thread-" + t["id"]) in dom for t in api_threads), (len(dom), len(api_threads)))
    # --- locate from the recommendation
    go(pg, "home"); pg.evaluate("history.replaceState(null,'','#home')")
    pg.click("#focus button[data-ui=open-thread]"); pg.wait_for_timeout(1200)
    box = pg.evaluate("(() => { const e = document.getElementById('thread-fxid-th-3'); const r = e.getBoundingClientRect(); return [e.open, r.top, r.bottom, innerHeight]; })()")
    rec("locate: Open on the recommendation expands and scrolls to the linked thread", box[0] and box[1] < box[3] and box[2] > 0, box)
    pg.reload(wait_until="load"); pg.wait_for_timeout(1500)
    rec("persistence: expanded state is remembered across reload", pg.evaluate("document.getElementById('thread-fxid-th-3').open") is True)
    # --- archive safety (UI + backend)
    card = thread_card(pg, "Fixture thread 2")
    rec("archive: thread card has no prominent Mark done; the entry is secondary", "Mark done" not in pg.inner_text(card) and pg.is_visible(card + " details.sec > summary"))
    imp0 = {k: [{f: v for f, v in x.items() if f in ("id", "status", "due", "start", "next_run")} for x in call(base, "/api/state")[1][k] if x.get("thread") == "fxid-th-2"] for k in ("queue", "deadlines", "schedule", "automations")}
    r = call(base, "/api/action", "POST", {"type": "done", "section": "threads", "id": "fxid-th-2"}, htoken)
    rec("archive: the BACKEND refuses to archive a thread with open tasks without acknowledgment (409 open_work + impact)",
        r[0] == 409 and r[1]["error"]["code"] == "open_work" and r[1]["error"]["details"][0]["impact"]["tasks"] >= 1, r)
    rec("archive: refused request changed nothing", st_of(base, "threads", "fxid-th-2").get("status", "active") == "active")
    open_sec(pg, card); n0 = len(posts)
    pg.click(card + " details.sec button[data-act=done]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    dt = pg.inner_text("#muse-actions-root [role=dialog]")
    rec("archive: UI shows an explicit impact summary before archiving", "Still attached" in dt and "open task" in dt and "does not delete or cancel anything" in dt, dt)
    pg.click("#muse-actions-root [role=dialog] button:has-text('Cancel')"); pg.wait_for_timeout(500)
    rec("archive: cancelling sends nothing and changes nothing", len(posts) == n0 and st_of(base, "threads", "fxid-th-2").get("status", "active") == "active")
    open_sec(pg, card); pg.click(card + " details.sec button[data-act=done]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    pg.click("#muse-actions-root [role=dialog] button.primary"); pg.wait_for_timeout(1800)
    imp1 = {k: [{f: v for f, v in x.items() if f in ("id", "status", "due", "start", "next_run")} for x in call(base, "/api/state")[1][k] if x.get("thread") == "fxid-th-2"] for k in ("queue", "deadlines", "schedule", "automations")}
    rec("archive: acknowledged archive succeeds", st_of(base, "threads", "fxid-th-2")["status"] == "done")
    rec("archive: tasks, deadlines, events and reminders are NOT deleted or changed by archiving", imp0 == imp1)
    a = [x for x in call(base, "/api/state")[1]["actions"] if x["target"] == "fxid-th-2" and x["type"] == "done"][0]
    rec("archive: the action log records what was still open", a["params"]["impact"]["tasks"] >= 1 and a["params"]["acknowledged_open_tasks"] is True)
    go(pg, "home"); pg.evaluate("location.hash='#thread=fxid-th-2'"); pg.wait_for_timeout(800)
    at = pg.inner_text("#thread-fxid-th-2")
    rec("archive: an archived thread with open work explains itself", "still attached" in at and "keep running" in at, at[:200])
    rec("archive: waiting tasks remain visible under the archived thread", "Fixture queue item" in at or "open task" in at)
    open_sec(pg, "#thread-fxid-th-2"); pg.click("#thread-fxid-th-2 details.sec button[data-act=reopen]"); pg.wait_for_timeout(1500)
    rec("archive: Reopen restores the thread", st_of(base, "threads", "fxid-th-2").get("status") == "active")
    # --- task Done does not archive the thread
    card3 = thread_card(pg, "Fixture thread 3")
    pg.click(card3 + " .rel button[data-act=done] >> nth=0"); pg.wait_for_timeout(1500)
    rec("archive: marking a task Done never archives its thread", st_of(base, "threads", "fxid-th-3").get("status", "active") == "active")
    # --- an unlinked recommendation is shown without a guessed link
    call(base, "/api/update", "POST", {"focus": {"title": "Fixture unlinked focus", "reason": "no link"}}, mtoken)
    go(pg, "home"); pg.wait_for_timeout(6500)
    rec("focus: an unlinked recommendation is still shown, with no guessed Open link", "Fixture unlinked focus" in pg.inner_text("#focus") and not pg.is_visible("#focus button[data-ui=open-thread]"))
    rec("home: no errors", not st["errors"], "; ".join(st["errors"]))
    ctx.close()
    # --- mobile: everything expanded still fits
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
    ctx.add_init_script("try{localStorage.setItem('muse-open', JSON.stringify({'area:research':true,'area:course':true,'area:purchase':true,'area:health':true,'area:life':true,'archived':true,'thread:fxid-th-1':true,'thread:fxid-th-3':true,'thread:fxid-th-7':true}))}catch(e){}")
    pg = ctx.new_page(); pg.goto(base + "/#home", wait_until="load"); pg.wait_for_timeout(1500)
    ov = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    pg.screenshot(path=os.path.join(OUT_DIR[0], "home-expanded-mobile.png"), full_page=True)
    rec("mobile: Home with all matters expanded has no horizontal overflow", not ov)
    ctx.close()


def row_sel(scope, text):
    return "%s .card-row:has-text('%s')" % (scope, text)


def snap_others(base, skip):
    s = call(base, "/api/state")[1]
    return {sec: sorted(({k: v for k, v in x.items() if k in ("id", "status", "due", "start", "next_run", "attendance", "planned_for")} for x in s[sec] if x["id"] not in skip), key=lambda r: r["id"])
            for sec in ("queue", "deadlines", "schedule", "automations", "threads")}


def negation_checks(browser, base, mtoken, htoken):
    posts = []
    ctx, pg, st = open_page(browser, "desktop", base, htoken, posts)
    go(pg, "home"); pg.wait_for_selector("#upcoming .card-row", timeout=8000)
    # ---- Event: Not attending (internal intent; never an external cancellation)
    before = snap_others(base, {"fxid-s-neg"})
    r = row_sel("#upcoming", "Fixture neg event")
    pg.click(r + " button[data-ui=menu]"); pg.wait_for_selector("#upcoming .menu-pop", timeout=3000)
    mt = pg.inner_text("#upcoming .menu-pop")
    rec("negation: an Event row offers Not attending in a ··· menu (and says what it does)", "Not attending" in mt and "does not cancel any registration or booking" in mt, mt)
    n0 = len(posts)
    pg.click("#upcoming .menu-pop button[data-act=not_attending]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    dt = pg.inner_text("#muse-actions-root [role=dialog]")
    rec("negation: the dialog separates the internal update from external commitments", "does not cancel any registration, booking or message" in dt and "Muse will ask you before doing anything outside" in dt, dt)
    pg.click("#muse-actions-root [role=dialog] button:has-text('Cancel')"); pg.wait_for_timeout(400)
    rec("negation: cancelling the dialog sends nothing", len(posts) == n0 and st_of(base, "schedule", "fxid-s-neg").get("attendance") is None)
    pg.click("#upcoming .menu-pop button[data-act=not_attending]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    with pg.expect_response(lambda x: x.url.endswith("/api/action")) as ri:
        pg.click("#muse-actions-root [role=dialog] button.primary")
    pg.wait_for_timeout(1500)
    e = st_of(base, "schedule", "fxid-s-neg")
    rec("negation: Not attending is stored as the human's intent, not as Done or cancelled", ri.value.status == 200 and e.get("attendance") == "not_going" and e["status"] == "confirmed", e)
    rec("negation: related deadlines, tasks, threads and other reminders are untouched", snap_others(base, {"fxid-s-neg"}) == before)
    rec("negation: the event leaves Upcoming", "Fixture neg event" not in pg.inner_text("#upcoming"))
    pg.evaluate("location.hash='#timeline'"); pg.wait_for_timeout(700)
    tr = pg.inner_text("#timeline-full")
    rec("negation: the Timeline keeps it, marked Not attending, with an Attending again path", "Fixture neg event" in tr and "Not attending" in tr, tr[:200])
    trow = row_sel("#timeline-full", "Fixture neg event")
    pg.click(trow + " button[data-ui=menu]"); pg.click("#timeline-full .menu-pop button[data-act=attend]"); pg.wait_for_timeout(1500)
    rec("negation: Attending again restores it (recoverable mis-click)", st_of(base, "schedule", "fxid-s-neg").get("attendance") is None)
    # Muse's feedback shows up only once it reports
    call(base, "/api/update", "POST", {"actions_seen": 9999}, mtoken)
    # ---- Reminder: Stop reminding is a REQUEST; only Muse's confirmation completes it
    def wait_poll(): pg.wait_for_timeout(6500)
    go(pg, "home"); pg.wait_for_selector("#upcoming .card-row", timeout=8000)
    r = row_sel("#upcoming", "Fixture solo reminder")
    pg.click(r + " button[data-ui=menu]"); pg.click("#upcoming .menu-pop button[data-act=stop_reminding]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    dt = pg.inner_text("#muse-actions-root [role=dialog]")
    rec("reminder: the dialog says it asks Muse and is not final until Muse confirms", "asks Muse to stop its own scheduled reminder" in dt and "until Muse confirms" in dt and "does not cancel anything outside" in dt, dt)
    pg.dblclick("#muse-actions-root [role=dialog] button.primary"); pg.wait_for_timeout(1800)
    toast = pg.inner_text("#muse-actions-root") if pg.query_selector("#muse-actions-root .ma-toast") else ""
    rec("reminder: the confirmation says 'waiting for Muse', not 'stopped'", "waiting for Muse" in toast and "Reminder stopped" not in toast, toast)
    acts = [a for a in call(base, "/api/state")[1]["actions"] if a["target"] == "fxid-a-solo" and a["type"] == "stop_reminding"]
    rec("reminder: a double click is one request", len(acts) == 1, len(acts))
    rec("reminder: the mirror is NOT changed by the click (the native task is Muse's)", st_of(base, "automations", "fxid-a-solo").get("status") in (None, "ok"))
    rt = pg.inner_text("#upcoming")
    rec("reminder: it stays listed as 'stop requested', not as stopped", "Fixture solo reminder" in rt and "Stop requested · waiting for Muse to confirm" in rt, rt[:300])
    pg.click(r + " button[data-ui=menu]"); mt = pg.inner_text("#upcoming .menu-pop")
    rec("reminder: while pending the menu offers to withdraw the request", "Cancel stop request" in mt, mt)
    aid = acts[0]["id"]
    # Muse cannot stop its native task -> the user sees a failure, not success
    call(base, "/api/update", "POST", {"actions_seen": aid, "action_results": [{"id": aid, "status": "unable", "note": "fixture scheduler refused"}]}, mtoken); wait_poll()
    rt = pg.inner_text("#upcoming")
    rec("reminder: when Muse cannot stop it, the failure is shown (not faked)", "Muse couldn't stop this reminder: fixture scheduler refused" in rt and "Stopped" not in rt, rt[:300])
    rec("reminder: after a failure it is still active and can be tried again", st_of(base, "automations", "fxid-a-solo").get("status") in (None, "ok"))
    if not pg.is_visible("#upcoming .menu-pop"): pg.click(r + " button[data-ui=menu]")
    pg.click("#upcoming .menu-pop button[data-act=stop_reminding]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    pg.click("#muse-actions-root [role=dialog] button.primary"); pg.wait_for_timeout(1800)
    aid2 = [a for a in call(base, "/api/state")[1]["actions"] if a["target"] == "fxid-a-solo" and a["type"] == "stop_reminding"][0]["id"]
    rec("reminder: retrying creates a new request", aid2 != aid)
    # Muse really stops it: updates the mirror and confirms
    call(base, "/api/update", "POST", {"automations": [{"id": "fxid-a-solo", "status": "paused"}], "actions_seen": aid2, "action_results": [{"id": aid2, "status": "completed", "note": "native task stopped"}]}, mtoken); wait_poll()
    rec("reminder: only after Muse confirms does it leave Upcoming", "Fixture solo reminder" not in pg.inner_text("#upcoming"))
    pg.evaluate("location.hash='#timeline'"); pg.wait_for_timeout(700)
    trow = row_sel("#timeline-full", "Fixture solo reminder")
    rec("reminder: a confirmed-stopped reminder stays in Timeline as Stopped (resumable)", pg.is_visible(trow) and "Stopped" in pg.inner_text(trow))
    pg.click(trow + " button[data-ui=menu]"); pg.click("#timeline-full .menu-pop button[data-act=resume_reminding]"); pg.wait_for_timeout(1800)
    rec("reminder: Resume is also a request until Muse confirms", st_of(base, "automations", "fxid-a-solo").get("status") == "paused" and "Resume requested · waiting for Muse to confirm" in pg.inner_text(trow))
    aid3 = [a for a in call(base, "/api/state")[1]["actions"] if a["target"] == "fxid-a-solo" and a["type"] == "resume_reminding"][0]["id"]
    call(base, "/api/update", "POST", {"automations": [{"id": "fxid-a-solo", "status": "ok"}], "actions_seen": aid3, "action_results": [{"id": aid3, "status": "completed"}]}, mtoken); wait_poll()
    go(pg, "home"); pg.wait_for_selector("#upcoming .card-row", timeout=8000)
    rec("reminder: once Muse re-enables it, it is back in Upcoming without a pending tag", "Fixture solo reminder" in pg.inner_text("#upcoming") and "waiting for Muse" not in pg.inner_text(row_sel("#upcoming", "Fixture solo reminder")))
    # ---- Task: Not doing + Restore + double click
    go(pg, "home"); pg.wait_for_selector("#upcoming .card-row", timeout=8000)
    r = row_sel("#upcoming", "Fixture plan tonight todo")
    pg.click(r + " button[data-ui=menu]"); pg.wait_for_selector("#upcoming .menu-pop", timeout=3000)
    pg.dblclick("#upcoming .menu-pop button[data-act=set_status]"); pg.wait_for_timeout(1800)
    acts = [a for a in call(base, "/api/state")[1]["actions"] if a["target"] == "fxid-q-p1" and a["type"] == "set_status"]
    rec("negation: Not doing marks the task dropped (not Done) and a double click is a single action", st_of(base, "queue", "fxid-q-p1")["status"] == "dropped" and len(acts) == 1, len(acts))
    rec("negation: the task leaves Upcoming", "Fixture plan tonight todo" not in pg.inner_text("#upcoming"))
    pg.evaluate("document.querySelector('#matters details[data-key=archived]').open = true; document.querySelector('#matters details[data-key=arch-recs]').open = true"); pg.wait_for_timeout(400)
    rrow = "#matters details[data-key=arch-recs] .kvl:has-text('Fixture plan tonight todo')"
    rec("negation: dropped tasks are kept under Archived with a Restore button", pg.is_visible(rrow) and "not doing" in pg.inner_text(rrow) and pg.is_visible(rrow + " button[data-act=reopen]"))
    pg.click(rrow + " button[data-act=reopen]"); pg.wait_for_timeout(1500)
    rec("negation: Restore brings the task back", st_of(base, "queue", "fxid-q-p1")["status"] == "todo")
    # ---- authority, sensitive path, no token
    rec("negation: Muse's token cannot click Not attending / Stop reminding (401)", call(base, "/api/action", "POST", {"type": "not_attending", "section": "schedule", "id": "fxid-s-neg"}, mtoken)[0] == 401
        and call(base, "/api/action", "POST", {"type": "stop_reminding", "section": "automations", "id": "fxid-a-solo"}, mtoken)[0] == 401)
    rec("negation: a past event, a routine and a non-event are rejected by the backend", call(base, "/api/action", "POST", {"type": "stop_reminding", "section": "automations", "id": "fxid-a-1"}, htoken)[0] == 422
        and call(base, "/api/action", "POST", {"type": "not_attending", "section": "queue", "id": "fxid-q-1"}, htoken)[0] == 422)
    rec("negation: no JS errors", not st["errors"], "; ".join(st["errors"]))
    ctx.close()
    ctx, pg, st = open_page(browser, "mobile", base, htoken)
    go(pg, "home"); pg.wait_for_selector("#upcoming .card-row", timeout=8000)
    pg.click("#upcoming button[data-ui=menu] >> nth=0"); pg.wait_for_selector("#upcoming .menu-pop", timeout=3000)
    ov = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    pg.screenshot(path=os.path.join(OUT_DIR[0], "menu-mobile.png"))
    rec("negation: mobile menu fits without horizontal scroll", not ov)
    ctx.close()


def interaction_checks(browser, base, mtoken, htoken, out):
    posts = []
    ctx, pg, st = open_page(browser, "desktop", base, htoken, posts)
    go(pg, "home"); pg.wait_for_selector("#in-progress button[data-act=done]", timeout=8000)
    first = pg.inner_text("#in-progress .item .t")
    with pg.expect_response(lambda r: r.url.endswith("/api/action")) as ri:
        pg.click("#in-progress .item button[data-act=done]")
    rec("interaction: Done click -> authorised POST /api/action 200", ri.value.status == 200, ri.value.status)
    pg.wait_for_timeout(1500)
    q = {x["id"]: x for x in call(base, "/api/state")[1]["queue"]}
    done_ids = [i for i, x in q.items() if x.get("status") == "done" and x["title"] == first]
    rec("interaction: state really changed in the backend (not just visually)", bool(done_ids) and q[done_ids[0]].get("human", {}).get("type") == "done")
    rec("interaction: UI reflects the change", first not in pg.eval_on_selector_all("#in-progress .item .t", "e=>e.map(x=>x.innerText)"))
    # sensitive confirmation goes through the protected dialog
    n0 = len(posts)
    pg.click("#needs-you .ask.sens button[data-act=confirm]"); pg.wait_for_selector("#muse-actions-root [role=dialog]", timeout=4000)
    rec("interaction: sensitive confirm shows protected dialog and sends nothing yet", len(posts) == n0)
    with pg.expect_response(lambda r: r.url.endswith("/api/action")) as ri:
        pg.click("#muse-actions-root [role=dialog] button.primary")
    rec("interaction: sensitive confirm applied only after dialog confirmation", ri.value.status == 200 and "sensitive_ack" in posts[-1])
    inbox = {x["id"]: x for x in call(base, "/api/state")[1]["inbox"]}
    rec("interaction: sensitive item confirmed by human", inbox["fxid-in-1"]["status"] == "confirmed")
    # decision with options -> choice recorded
    pg.wait_for_timeout(800)
    pg.click("#needs-you .ask button[data-option='Option B']"); pg.wait_for_timeout(1200)
    inbox = {x["id"]: x for x in call(base, "/api/state")[1]["inbox"]}
    rec("interaction: decision option recorded as choice", inbox["fxid-in-2"].get("choice") == "Option B" and inbox["fxid-in-2"]["status"] == "resolved")
    # stage change on a thread card
    card1 = thread_card(pg, "Fixture thread 1")
    pg.click(card1 + " button[data-act=set_stage][aria-pressed=false] >> nth=0"); pg.wait_for_timeout(1500)
    th = {x["id"]: x for x in call(base, "/api/state")[1]["threads"]}
    rec("interaction: thread stage change persisted", th["fxid-th-1"]["stage"] != "Write" or th["fxid-th-3"]["stage"] != "Look")
    # scripted clicks must be ignored
    go(pg, "home"); n1 = len(posts)
    pg.evaluate("document.querySelector('#in-progress button[data-act=done]').click()"); pg.wait_for_timeout(900)
    rec("interaction: script-generated (untrusted) clicks do nothing", len(posts) == n1)
    rec("interaction: actions are logged and visible to Muse (unseen > 0)", call(base, "/api/state")[1]["unseen_actions"] >= 4)
    rec("interaction: no errors during interactions", not st["errors"], "; ".join(st["errors"]))
    ctx.close()
    ui_action_checks(browser, base, mtoken, htoken)
    # no token -> unlock dialog, nothing sent
    posts2 = []
    ctx, pg, st = open_page(browser, "desktop", base, None, posts2)
    go(pg, "home"); pg.wait_for_selector("#in-progress button[data-act=done]", timeout=8000)
    pg.click("#in-progress .item button[data-act=done]"); pg.wait_for_selector("#muse-actions-root input[type=password]", timeout=4000)
    rec("interaction: without token a click asks to unlock and sends nothing", not posts2)
    ctx.close()
    # token/role separation
    rec("auth: Muse token cannot click (401)", call(base, "/api/action", "POST", {"type": "done", "section": "queue", "id": "fxid-q-1"}, mtoken)[0] == 401)
    rec("auth: human token cannot publish (401)", call(base, "/api/update", "POST", {"heartbeat": True}, htoken)[0] == 401)
    rec("auth: Muse cannot answer a sensitive item (422)", call(base, "/api/update", "POST", {"inbox": [{"id": "fxid-in-3", "sensitive": True}]}, mtoken)[0] == 200
        and call(base, "/api/update", "POST", {"inbox": [{"id": "fxid-in-3", "status": "confirmed"}]}, mtoken)[0] == 422)
    code, res = call(base, "/api/update", "POST", {"actions_seen": 9999}, mtoken)
    rec("auth: Muse can mark human actions as seen", code == 200 and call(base, "/api/state")[1]["unseen_actions"] == 0)


def run(a, base):
    rec("server reachable", wait_up(base))
    if not checks[-1]["ok"]: return
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        if a.mode == "smoke-lite":      # verifying a ROLLBACK: the older release may predate today's page contract
            for vp in VIEWPORTS:
                ctx, pg, st = open_page(browser, vp, base)
                txt = pg.evaluate("document.body.innerText.length"); ov = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
                rec("rollback/%s: page renders (non-blank)" % vp, txt > 100, txt)
                rec("rollback/%s: no JS/console errors" % vp, not st["errors"], "; ".join(st["errors"]))
                rec("rollback/%s: no horizontal scroll" % vp, not ov)
                ctx.close()
            return
        if a.mode == "smoke":
            for vp in VIEWPORTS:
                ctx, pg, st = open_page(browser, vp, base)
                for v in VIEWS: assess(vp, pg, st, "prod", v, None, a.out)
                ctx.close()
            return
        rec("API: unauthenticated write rejected (401)", call(base, "/api/update", "POST", {"heartbeat": True})[0] == 401)
        rec("API: unauthenticated action rejected (401)", call(base, "/api/action", "POST", {"type": "done", "section": "queue", "id": "x"})[0] == 401)
        rec("API: dashboard endpoints are read-only (405 on POST /api/state)", call(base, "/api/state", "POST", {})[0] == 405)
        rec("API: invalid update rejected with 422", call(base, "/api/update", "POST", {"queue": [{"id": "a", "status": "bogus"}]}, a.token)[0] == 422)
        rec("API: /api/state leaks no tokens", a.token not in json.dumps(call(base, "/api/state")[1]) and a.human_token not in json.dumps(call(base, "/api/state")[1]))
        for vp in VIEWPORTS:       # empty state
            ctx, pg, st = open_page(browser, vp, base)
            for v in VIEWS: assess(vp, pg, st, "empty", v, None, a.out)
            ctx.close()
        fx = fixture(call(base, "/api/state")[1]["today"]); payload = dict(fx)
        code, body = call(base, "/api/update", "POST", payload, a.token)
        rec("API: authenticated fixture update accepted", code == 200, body)
        if code != 200: return
        for vp in VIEWPORTS:
            ctx, pg, st = open_page(browser, vp, base)
            pg.evaluate("window.__marker = 1")
            for v in VIEWS: assess(vp, pg, st, "seeded", v, fx, a.out)
            call(base, "/api/update", "POST", {"journal": [{"message": "Fixture live-update marker 12345", "kind": "note"}]}, a.token)
            go(pg, "log"); pg.click("#log button[data-tab=activity]")
            ok = False
            for _ in range(14):
                pg.wait_for_timeout(1000)
                if pg.evaluate("document.body.innerText.includes('Fixture live-update marker 12345')"): ok = True; break
            rec("seeded/%s: polls /api/state and updates without reload" % vp, ok and pg.evaluate("window.__marker === 1"))
            theme_checks(pg, vp, a.out)
            ctx.close()
        interaction_checks(browser, base, a.token, a.human_token, a.out)
        home_lite_checks(browser, base, a.token, a.human_token)
        papers_checks(browser, base, a.token, a.human_token)
        long_summary_checks(browser, base, a.human_token)
        monitor_checks(browser, base)
        week_checks(browser, base)
        negation_checks(browser, base, a.token, a.human_token)
        context_checks(browser, base, a.token, a.chronicle_token, a.human_token)
        work_checks(browser, base, a.token, a.chronicle_token)
        wall_checks(browser, base, a.token, a.human_token, a.out)
        lines_checks(browser, base, a.token)
        overview_dedupe_checks(browser, base, a.token)
        health_checks(browser, base, a.token)
        compute_checks(browser, base)
        lectures_checks(browser, base)
        rec("API: unauthenticated write still rejected after tests", call(base, "/api/update", "POST", {"heartbeat": True})[0] == 401)
        browser.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True); ap.add_argument("--base", required=True)
    ap.add_argument("--token"); ap.add_argument("--human-token", dest="human_token", default=""); ap.add_argument("--chronicle-token", dest="chronicle_token", default=""); ap.add_argument("--out", required=True)
    a = ap.parse_args(); base = a.base.rstrip("/"); os.makedirs(a.out, exist_ok=True); OUT_DIR[0] = a.out; _BASE[0] = base
    global NYZ
    from zoneinfo import ZoneInfo
    NYZ = ZoneInfo("America/New_York")
    try: run(a, base)
    except Exception as e: rec("checks runner crashed", False, repr(e))
    json.dump({"ok": all(c["ok"] for c in checks) and bool(checks), "checks": checks}, open(os.path.join(a.out, "checks.json"), "w"), indent=1)


main()
