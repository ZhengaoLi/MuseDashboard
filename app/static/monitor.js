(function () {
  "use strict";
  // Read-only wall monitor: 1920x1080, no scrolling, no clicks. Everything comes from GET /api/state.
  var POLL_MS = 10000, S = null, lost = false, loadedAt = Date.now(), DAY = 86400;

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null && text !== "") e.textContent = String(text);
    return e;
  }
  function add(p) { for (var i = 1; i < arguments.length; i++) if (arguments[i]) p.appendChild(arguments[i]); return p; }
  function nowS() { return Date.now() / 1000; }
  function tz() { return (S && S.tz) || undefined; }

  // ---------- data helpers ----------
  function thr(id) { for (var i = 0; i < S.threads.length; i++) if (S.threads[i].id === id) return S.threads[i]; return null; }
  function isTest(r) { var n = r.title || r.name || ""; return /^(zz-|e2e-|hook-e2e)/i.test(r.id || "") || /^(E2E\b|ACCEPTANCE TEST)/i.test(n); }
  function vis(r) { return !r.merged_into && !isTest(r); }
  function closed(r) { return r.status === "done" || r.status === "dropped"; }
  function pr(p) { var o = { p0: 0, p1: 1, p2: 2, p3: 3 }; return o[p] === undefined ? 9 : o[p]; }
  function threadTitle(r) { var t = r.thread && thr(r.thread); return t ? t.title : ""; }
  function line(note) {
    if (!note) return "";
    var seg = String(note).split(/[；;。\n]/).map(function (x) { return x.trim(); }).filter(Boolean);
    if (!seg.length) return ""; var out = seg[0]; if (out.length < 14 && seg[1]) out += "；" + seg[1]; return out;
  }

  // ---------- time ----------
  function parts(ts, opt) { return new Date(ts * 1000).toLocaleString("en-US", Object.assign({ timeZone: tz() }, opt)); }
  function hhmm(ts) { return new Date(ts * 1000).toLocaleTimeString("en-GB", { timeZone: tz(), hour: "2-digit", minute: "2-digit", hourCycle: "h23" }); }
  function dayKey(ts) { return new Date(ts * 1000).toLocaleDateString("en-CA", { timeZone: tz() }); }
  function dayLabel(ts, n) {
    var d = dayKey(ts), t = dayKey(n), tm = dayKey(n + DAY);
    if (d === t) return "TODAY"; if (d === tm) return "TOMORROW";
    return parts(ts, { weekday: "long", month: "short", day: "numeric" }).toUpperCase();
  }
  function span(s) {
    s = Math.abs(Math.round(s)); var m = Math.floor(s / 60);
    if (m < 1) return "now"; if (m < 60) return m + "m";
    var hr = Math.floor(m / 60); if (hr < 24) return hr + "h " + (m % 60 ? (m % 60) + "m" : "");
    var d = Math.floor(hr / 24); return d + "d" + (hr % 24 ? " " + (hr % 24) + "h" : "");
  }
  function countdown(ts, n) { var d = ts - n; return d < 0 ? "overdue " + span(d) : "in " + span(d); }
  function urgency(ts, n) { var d = ts - n; return d < 0 ? "red" : d < 86400 ? "red" : d < 3 * 86400 ? "amber" : ""; }

  // ---------- layout helpers ----------
  function panel(id) { var p = document.getElementById(id), r = p.querySelector(".rows"); r.textContent = ""; return { p: p, r: r }; }
  // append rows until the panel is full; the rest is summarised as "+N more" (nothing scrolls)
  function fill(box, rows, emptyMsg) {
    var r = box.r;
    if (!rows.length) { r.appendChild(h("div", "empty", emptyMsg || "Nothing.")); return; }
    rows.forEach(function (x) { r.appendChild(x); });
    var shown = rows.length, more = h("div", "more");
    function over() { return r.scrollHeight > r.clientHeight + 1; }
    if (over()) {
      for (var k = rows.length - 1; k >= 3 && over(); k--) if (rows[k].classList.contains("wrap")) rows[k].classList.remove("wrap");     // first win height back: rows below the top three go to one line, before any row is dropped
    }
    if (over()) {
      r.appendChild(more);
      while (shown > 1 && over()) { r.removeChild(rows[shown - 1]); shown--; more.textContent = "+" + (rows.length - shown) + " more"; }
      if (shown === rows.length) r.removeChild(more);
    }
  }
  function row(whenTxt, whenCls, title, sub, side, sideCls, extra) {
    var r = h("div", "row" + (extra ? " " + extra : "")), m = h("div", "main");
    if (whenTxt !== null) r.appendChild(h("div", "when " + (whenCls || ""), whenTxt));
    add(m, h("div", "t", title), sub ? h("div", "s", sub) : null);
    r.appendChild(m);
    if (side) r.appendChild(h("div", "side " + (sideCls || ""), side));
    return r;
  }

  // ---------- panels ----------
  function renderHeader() {
    var n = nowS();
    document.getElementById("clock").textContent = hhmm(n);
    document.getElementById("fclock").textContent = hhmm(n);
    var hl0 = S.health || {}, tight = ((hl0.automations || []).length + (hl0.clashes || []).length) > 0;       // something needs a look: the header gives it room
    document.getElementById("date").textContent = parts(n, tight ? { weekday: "short", month: "short", day: "numeric" } : { weekday: "long", month: "long", day: "numeric" });
    var el = document.getElementById("pulse"), t = document.getElementById("pulse-text"), m = S.muse;
    el.className = "pulse " + (lost ? "lost" : m.freshness);
    var age = (Date.parse(S.server_time) - Date.parse(m.last_update)) / 1000;
    if (lost) t.textContent = "Connection lost — showing last data";
    else if (m.freshness === "never") t.textContent = "Muse hasn't reported yet";
    else if (m.freshness === "stale") t.textContent = "No update from Muse in " + span(age);
    else t.textContent = "Muse updated " + span(age) + " ago";
  }
  function hm(m) { var hr = Math.floor(m / 60), mi = m % 60; return hr ? hr + "h" + (mi ? " " + mi + "m" : "") : mi + "m"; }
  function renderCounts(dl, tasks, ev, needs) {
    var c = document.getElementById("counts"); c.textContent = "";
    function k(n, label, hot) { var s = h("span", hot ? "hot" : ""); add(s, h("b", null, n), document.createTextNode(label)); c.appendChild(s); }
    k(needs, "needs you", needs > 0); k(dl.overdue + dl.soon, "due ≤ 3 days", dl.overdue > 0); k(tasks, "to do"); k(ev, "events today");
    var hl = S.health || {}, na = (hl.automations || []).length, nc = (hl.clashes || []).length;
    if (na) k(na, na === 1 ? "automation to check" : "automations to check", true);
    if (nc) k(nc, nc === 1 ? "clash" : "clashes", true);
    c.classList.toggle("dense", !!(na || nc));
    var wk = (S.work && S.work.days) || [], td = wk[wk.length - 1], sum = wk.reduce(function (a, d) { return a + (d.office_minutes || 0); }, 0);
    if (td && td.office_minutes) k(hm(td.office_minutes), td.ongoing ? "at office now" : "at office today");
    if (sum && !(na || nc)) k(hm(sum), "at office \u00b7 7d");          // the weekly total makes room when something needs a look
  }
  function focusPanel(n) {
    var b = panel("p-focus"), f = S.focus;
    if (!f || !f.title) { fill(b, [], "No recommendation right now."); return; }
    var r = b.r; r.appendChild(h("div", "ft", f.title));
    if (f.reason) r.appendChild(h("div", "fr", f.reason));
    var due = f.deadline && Date.parse(f.deadline);
    if (due) { var ts = due / 1000; r.appendChild(h("div", "fm " + urgency(ts, n), "Due " + dayLabel(ts, n).toLowerCase() + " " + hhmm(ts) + " · " + countdown(ts, n))); }
  }
  function needsPanel() {
    var b = panel("p-needs"), open = S.inbox.filter(function (i) { return vis(i) && (i.status === "open" || i.status === undefined); });
    b.p.hidden = !open.length; if (!open.length) return open;
    fill(b, open.map(function (i) { return row(null, "", i.title, line(i.detail), "", "", "wrap"); }));
    return open;
  }
  function events(n) {
    return S.schedule.filter(function (e) {
      if (!vis(e) || e.status === "cancelled" || e.attendance === "not_going") return false;
      var end = e.end ? Date.parse(e.end) / 1000 : NaN;
      return (isNaN(end) ? e.when_ts + 3600 : end) > n;
    }).sort(function (a, c) { return a.when_ts - c.when_ts; }).filter(function (e, i, all) {      // the same thing recorded twice (same title, same start) is shown once
      return !all.slice(0, i).some(function (x) { return x.title === e.title && x.when_ts === e.when_ts; });
    });
  }
  function clashOf(id) {                 // the server finds overlapping events (S.health.clashes); a row only says so
    var c = ((S.health || {}).clashes || []).filter(function (x) { return x.a === id || x.b === id; })[0];
    return c ? { other: c.a === id ? c.b_title : c.a_title, same_title: c.same_title } : null;
  }
  function todayPanel(evs, n) {
    var b = panel("p-today"), tm = dayKey(n + DAY), rows = [], last = "";
    evs.filter(function (e) { return dayKey(e.when_ts) <= tm; }).forEach(function (e) {
      var lab = dayLabel(e.when_ts, n); if (lab !== last) { rows.push(h("div", "day", lab)); last = lab; }
      var end = e.end ? Date.parse(e.end) / 1000 : NaN, ongoing = e.when_ts <= n;
      var loc = /^https?:/i.test(e.location || "") ? "online" : (e.location || "");
      var sub = [loc, e.status === "tentative" ? "tentative" : ""].filter(Boolean).join(" · ");
      var cl = clashOf(e.id); if (cl) sub = (cl.same_title ? "\u26A0 possible duplicate" : "\u26A0 clashes with " + cl.other) + (sub ? " \u00B7 " + sub : "");
      var r = row(hhmm(e.when_ts) + (isNaN(end) ? "" : "–" + hhmm(end)), ongoing ? "amber" : "", e.title, sub, ongoing ? "NOW" : (e.when_ts - n < 6 * 3600 ? "in " + span(e.when_ts - n) : ""), ongoing ? "amber" : "", ongoing ? "now compact wrap" : "compact wrap");
      r.querySelector(".when").style.width = "160px"; if (cl) r.querySelector(".s").classList.add("warn"); rows.push(r);
    });
    fill(b, rows, "Nothing scheduled for today or tomorrow.");
  }
  function deadlinesPanel(n) {
    var b = panel("p-deadlines"), cnt = { overdue: 0, soon: 0 };
    var dl = S.deadlines.filter(function (d) { return vis(d) && d.status === "open" && d.when_ts && d.when_ts < n + 21 * DAY; })
      .sort(function (a, c) { return a.when_ts - c.when_ts; });
    dl.forEach(function (d) { if (d.when_ts < n) cnt.overdue++; else if (d.when_ts < n + 3 * DAY) cnt.soon++; });
    fill(b, dl.map(function (d) {
      var u = urgency(d.when_ts, n), t = threadTitle(d);
      return row(dayLabel(d.when_ts, n) === "TODAY" || dayLabel(d.when_ts, n) === "TOMORROW" ? dayLabel(d.when_ts, n)[0] + dayLabel(d.when_ts, n).slice(1).toLowerCase() : parts(d.when_ts, { month: "short", day: "numeric" }),
        u, d.title, [hhmm(d.when_ts), t && t !== d.title ? t : ""].filter(Boolean).join(" · "), countdown(d.when_ts, n), u, "compact wrap");
    }), "No open deadlines in the next 3 weeks.");
    return cnt;
  }
  function tasksPanel() {
    var b = panel("p-tasks");
    var q = S.queue.filter(function (x) { return vis(x) && !closed(x) && x.status !== "waiting"; });
    function rank(x) { return x.plan_state === "overdue" ? 0 : x.plan_state === "today" ? 1 : x.plan_state === "tomorrow" ? 3 : 2; }
    q.sort(function (a, c) { return rank(a) - rank(c) || pr(a.priority) - pr(c.priority) || (a.order || 99) - (c.order || 99); });
    var HINT = { morning: "morning", afternoon: "afternoon", evening: "evening", tonight: "tonight" };
    fill(b, q.map(function (x) {
      var r = h("div", "row"), m = h("div", "main"), t = h("div", "t", x.title), th = threadTitle(x);
      if (x.plan_state === "today") t.appendChild(h("span", "tag", "today" + (HINT[x.time_hint] ? " · " + HINT[x.time_hint] : "")));
      else if (x.plan_state === "overdue") t.appendChild(h("span", "tag red", "missed"));
      else if (x.plan_state === "tomorrow") t.appendChild(h("span", "tag", "tomorrow"));
      var sub = [th && th !== x.title ? th : "", line(x.note)].filter(Boolean).join(" · ");
      add(m, t, sub ? h("div", "s", sub) : null);
      add(r, h("div", "pri " + (x.priority || ""), x.priority ? x.priority.toUpperCase() : "·"), m);
      if (x.status === "blocked") r.appendChild(h("div", "side red", "Blocked"));
      return r;
    }), "Nothing on the list.");
    return q.length;
  }
  function waitingPanel() {
    var b = panel("p-waiting"), by = {}, groups = [];
    S.queue.forEach(function (x) {
      if (!vis(x) || x.status !== "waiting") return;
      var th = x.thread && thr(x.thread); if (th && closed(th)) return;
      var k = th ? th.id : "q:" + x.id;
      if (!by[k]) { by[k] = { th: th, qs: [], upd: "" }; groups.push(by[k]); }
      by[k].qs.push(x); var u = (th && th.updated_at) || x.updated_at || ""; if (u > by[k].upd) by[k].upd = u;
    });
    groups.sort(function (a, c) { return a.upd < c.upd ? 1 : a.upd > c.upd ? -1 : 0; });
    fill(b, groups.map(function (g) {
      var title = g.th ? g.th.title : g.qs[0].title, sub = g.qs.map(function (x) { return x.title; }).join(" · ");
      return row(null, "", title, sub, g.qs.length > 1 ? g.qs.length + " waiting" : "", "mut");
    }), "Nothing is waiting on anyone.");
  }
  function weekPanel(evs, n) {
    var b = panel("p-week"), tm = dayKey(n + DAY), rows = [], by = {}, order = [];
    evs.filter(function (e) { return dayKey(e.when_ts) > tm && e.when_ts < n + 7 * DAY; }).forEach(function (e) {
      if (!by[e.title]) { by[e.title] = []; order.push(e.title); }
      by[e.title].push(e);
    });
    order.forEach(function (t) {
      var g = by[t], e = g[0];
      if (g.length === 1) { rows.push(row(parts(e.when_ts, { weekday: "short", day: "numeric" }), "", t, "", hhmm(e.when_ts), "mut", "compact wrap")); return; }
      var same = g.every(function (x) { return hhmm(x.when_ts) === hhmm(e.when_ts); }), days = g.map(function (x) { return parts(x.when_ts, { weekday: "short" }); });
      rows.push(row(parts(e.when_ts, { weekday: "short", day: "numeric" }), "", t, days.join(" \u00b7 ") + (same ? "" : " \u00b7 times vary"), (same ? hhmm(e.when_ts) + "  " : "") + "\u00d7" + g.length, "mut", "compact wrap"));
    });
    fill(b, rows, "Nothing else this week.");
  }
  function papersPanel() {
    var b = panel("p-papers"), ps = (S.papers || []).filter(function (p) { return p.status !== "not_relevant"; });
    var latest = ps.reduce(function (m, p) { return p.rec_date > m ? p.rec_date : m; }, "");
    var today = ps.filter(function (p) { return p.rec_date === latest; });
    fill(b, today.map(function (p) { return row(null, "", p.title, "", p.status === "saved" ? "saved" : "", "green", "compact"); }), "No papers recommended yet.");
  }

  // COMPUTE: the server's GPU, the job holding it, the disks. One glance: is the experiment running, does it look stuck, is a disk filling.
  // Drawn only once the probe has reported; a reading older than ten minutes is greyed and says so, never shown as current. Fixed size (no "+N more"): the disks line must never be the part that gets cut.
  function gbs(mb) { return (mb / 1024).toFixed(1); }          // nvidia-smi reports MiB
  function computePanel() {
    var sec = document.getElementById("p-compute"), c = S.compute, g = c && c.gpu, disks = (c && c.disks) || [];
    var h2 = sec.querySelector("h2"), old = h2.querySelector(".hd"); if (old) h2.removeChild(old);
    if (!c || c.status === "never" || (!g && !disks.length)) { sec.hidden = true; return; }
    sec.hidden = false; sec.classList.toggle("stale", c.status === "stale");
    var hd = h("span", "hd"), ho = c.host || {}, stale = c.status === "stale";   // CPU, memory and the disks sit on the title line, so they cost no height; an old reading shows only how old it is
    function chip(label, pct, warn, over) { hd.appendChild(add(h("span", "dk" + (pct >= over ? " over" : pct >= warn ? " warn" : ""), label), h("b", "", pct + "%"))); }
    if (stale) hd.appendChild(h("span", "age stale", "no reading for " + span(c.age_seconds)));
    else {
      if (typeof ho.cpu_pct === "number") chip("CPU", ho.cpu_pct, 85, 95);
      if (ho.mem_total_gb > 0 && typeof ho.mem_avail_gb === "number") chip("RAM", Math.round(100 * (ho.mem_total_gb - ho.mem_avail_gb) / ho.mem_total_gb), 85, 95);
      disks.forEach(function (d) {
        var cls = (c.disks_over || []).indexOf(d.mount) >= 0 ? " over" : (c.disks_warn || []).indexOf(d.mount) >= 0 ? " warn" : "";
        hd.appendChild(add(h("span", "dk" + cls, d.mount), h("b", "", d.used_pct + "%")));
      });
    }
    h2.appendChild(hd);
    var b = panel("p-compute"), r = b.r;
    if (g) {
      var top = h("div", "cx"), bar = h("div", "bar"), fillb = h("i"); fillb.style.width = Math.max(2, g.util_pct) + "%"; bar.appendChild(fillb);
      add(top, h("span", "big", g.util_pct + "%"), h("span", "lab", "GPU"), bar, h("span", "sub", gbs(g.mem_used_mb) + " / " + gbs(g.mem_total_mb) + " GiB"),
          g.temp_c !== null && g.temp_c !== undefined ? h("span", "sub" + (g.temp_c >= 85 ? " over" : g.temp_c >= 80 ? " warn" : ""), g.temp_c + "\u00b0C") : null);
      r.appendChild(top);
    }
    var jobs = c.jobs || [];
    if (jobs.length) {
      var j = jobs[0], extra = jobs.length > 1 ? "+" + (jobs.length - 1) + " more on the GPU" : "";
      var jr = row(null, "", j.label || j.name, extra, hm(j.running_min) + " \u00b7 " + gbs(j.gpu_mem_mb) + " GiB", "", "compact");
      if (c.possibly_stalled) {                                    // a hint, not a verdict: the GPU has done nothing for a while although a job holds it
        var s2 = jr.querySelector(".s") || jr.querySelector(".main").appendChild(h("div", "s"));
        s2.textContent = "GPU idle " + hm(c.gpu_idle_min) + " \u2014 may be stalled"; s2.classList.add("warn");
      }
      r.appendChild(jr);
    } else if (g) r.appendChild(h("div", "cx none", "No job on the GPU"));
  }

  // "last change" per panel, from the newest updated_at of the records behind it. Thresholds (hours) differ per panel:
  // a schedule or to-do list that is a day old is suspect, a project list is not. Only the colour warns; it never hides anything.
  var AGE = [["p-focus", function () { return S.focus && [S.focus.updated_at]; }, 12, 36],
             ["p-today", function () { return rec("schedule"); }, 24, 72], ["p-week", function () { return rec("schedule"); }, 24, 72],
             ["p-deadlines", function () { return rec("deadlines"); }, 72, 168], ["p-tasks", function () { return rec("queue"); }, 8, 24],
             ["p-waiting", function () { return rec("threads"); }, 24, 72]];
  function rec(sec) { return (S[sec] || []).map(function (x) { return x.updated_at; }); }
  function agePanels(n) {
    AGE.forEach(function (a) {
      var h2 = document.querySelector("#" + a[0] + " h2"), old = h2.querySelector(".age"), list = a[1]() || [], t = 0;
      if (old) h2.removeChild(old);
      list.forEach(function (u) { var v = Date.parse(u) / 1000; if (v > t) t = v; });
      if (!t) return;
      var d = n - t, cls = d > a[3] * 3600 ? "stale" : d > a[2] * 3600 ? "aging" : "";
      h2.appendChild(h("span", "age " + cls, d < 60 ? "changed just now" : "changed " + span(d).trim() + " ago"));
    });
  }

  // ---------- focus view: ONE thread as the whole environment (the overview is the ambient mode) ----------
  // Only recorded data is drawn. A part with no data is left out (no objective, estimate, material or impact is ever invented).
  var AREA = { research: "Research", course: "Course", career: "Career", admin: "Admin", purchase: "Purchase", logistics: "Logistics", health: "Health", life: "Life", system: "System" };
  var HUE = { research: ["92,104,255", "28,170,176", "190,120,255"], course: ["255,160,70", "230,90,110", "255,210,120"], career: ["70,200,140", "60,140,255", "150,220,120"],
              admin: ["150,160,190", "90,110,160", "200,200,225"], purchase: ["255,120,160", "255,190,100", "200,120,255"], logistics: ["90,190,255", "60,120,220", "120,220,200"],
              health: ["255,110,130", "120,220,170", "255,170,150"], life: ["255,190,110", "255,110,170", "170,140,255"], system: ["140,150,170", "90,100,130", "170,180,200"] };
  var lastOk = 0;
  function wallThread() {
    var w = S && S.wall; if (!w || w.mode !== "focus") return null;
    var t = thr(w.thread); return t && !closed(t) ? t : null;
  }
  // What the wall shows. 1) what the human chose (the wall state) always wins. 2) Otherwise a commitment that is already confirmed
  // (a calendar event linked to a thread, 20 min - 3 h long) takes the screen from 10 min before it starts to 5 min after it ends.
  // Muse's own suggestions (tentative events) never take the screen; they are only shown as "proposed" in the overview.
  // This is derived from the state on every poll; nothing is written and it cannot outlive the event.
  var AUTO_LEAD = 10 * 60, AUTO_TAIL = 5 * 60, AUTO_MIN = 20 * 60, AUTO_MAX = 3 * 3600;
  function autoLease(n) {
    var best = null;
    (S.schedule || []).forEach(function (e) {
      if (!vis(e) || !e.thread || e.status !== "confirmed" || e.attendance === "not_going" || !e.when_ts) return;
      var t = thr(e.thread); if (!t || closed(t)) return;
      var end = e.end ? Date.parse(e.end) / 1000 : e.when_ts + 3600, dur = end - e.when_ts;
      if (dur < AUTO_MIN || dur > AUTO_MAX || n < e.when_ts - AUTO_LEAD || n > end + AUTO_TAIL) return;
      if (!best || e.when_ts < best.start) best = { t: t, event: e, start: e.when_ts, end: end };
    });
    return best;
  }
  function target(n) {
    var t = wallThread();
    if (t) return { t: t, auto: null };
    var a = autoLease(n);
    return a ? { t: a.t, auto: a } : null;
  }
  // blocks Muse has proposed (tentative, linked to a thread): shown, never acted on
  function proposals(n) {
    return (S.schedule || []).filter(function (e) {
      if (!vis(e) || !e.thread || e.status !== "tentative" || !e.when_ts || !thr(e.thread)) return false;
      var end = e.end ? Date.parse(e.end) / 1000 : e.when_ts + 3600;
      return end > n && e.when_ts - n < 12 * 3600;
    }).sort(function (a, c) { return a.when_ts - c.when_ts; });
  }
  function renderProposals(n, focusing) {
    var el = document.getElementById("proposed"), ps = focusing ? [] : proposals(n); el.textContent = ""; el.hidden = !ps.length;
    if (!ps.length) return;
    var e = ps[0], end = e.end ? Date.parse(e.end) / 1000 : e.when_ts + 3600, th = thr(e.thread);
    add(el, h("b", null, "PROPOSED"), h("span", "pt", hhmm(e.when_ts) + "\u2013" + hhmm(end) + "  " + (th ? th.title : e.title)), h("span", "ph", "waiting for your OK" + (ps.length > 1 ? "  \u00b7  +" + (ps.length - 1) + " more" : "")));
  }
  function setMode(focus) {
    document.getElementById("screen").classList.toggle("focusing", focus);
    document.getElementById("over-main").hidden = focus;
    document.getElementById("focus-main").hidden = !focus;
  }
  function when(ts, n) {
    var d = dayKey(ts), t = dayKey(n);
    return d === t ? hhmm(ts) : d === dayKey(n - DAY) ? "Yesterday " + hhmm(ts) : parts(ts, { month: "short", day: "numeric" });
  }
  // text with its "atoms" kept whole: a hyphen/slash compound or date (Self-evolving, 10/27-11/9) and a short bracket group never break across lines
  var ATOM = /([A-Za-z0-9]+(?:[-‐–\/][A-Za-z0-9]+)*[（(][^）)]{1,24}[）)])|([A-Za-z0-9]+(?:[-‐–\/][A-Za-z0-9]+)+)|([（(][^）)]{1,24}[）)])/g;      // "Agent (main)" stays together too
  function rich(el, text) {
    el.textContent = ""; text = String(text || "").replace(/ ([+&\/\u00b7\u2014\u2013]) /g, "\u00a0$1 "); ATOM.lastIndex = 0;      // an operator ("+", "—") stays on the line of the word before it, never starts a line
   
    var last = 0, m;
    while ((m = ATOM.exec(text))) {
      if (m[0].length > 30) continue;                                       // a very long token may break rather than overflow
      if (m.index > last) el.appendChild(document.createTextNode(text.slice(last, m.index)));
      el.appendChild(h("span", "nb", m[0])); last = m.index + m[0].length;
    }
    if (last < text.length) el.appendChild(document.createTextNode(text.slice(last)));
    return el;
  }
  function show(id, text, plain) { var e = document.getElementById(id); e.hidden = !text; if (plain) e.textContent = text || ""; else rich(e, text); return e; }
  // only what is genuinely urgent may break in: an event about to start, a deadline within 3 h, an open alert. Everything else waits.
  function urgentList(n) {
    var out = [];
    events(n).forEach(function (e) { var d = e.when_ts - n; if (d < 15 * 60 && d > -5 * 60) out.push({ k: 0, txt: e.title + (d <= 0 ? " is starting now" : " starts in " + span(d)) }); });
    S.deadlines.forEach(function (d) { var x = d.when_ts - n; if (vis(d) && d.status === "open" && d.when_ts && x > 0 && x < 3 * 3600) out.push({ k: 1, txt: d.title + " due in " + span(x) }); });
    S.inbox.forEach(function (i) { if (vis(i) && i.kind === "alert" && (i.status === "open" || i.status === undefined)) out.push({ k: 2, txt: i.sensitive ? "An alert needs you" : i.title }); });   // a sensitive item never shows its words on the wall
    return out.sort(function (a, c) { return a.k - c.k; });
  }
  // a recorded next step may list several steps; split only at top-level separators (a ';' inside brackets stays where it is)
  function splitTop(s) {
    var out = [], depth = 0, cur = "";
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i);
      if ("（([【".indexOf(ch) >= 0) depth++; else if ("）)]】".indexOf(ch) >= 0) depth = Math.max(0, depth - 1);
      if ((ch === "；" || ch === ";" || ch === "\n") && depth === 0) { if (cur.trim()) out.push(cur.trim()); cur = ""; } else cur += ch;
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
  }
  // how much of `text` is already said by `others` (share of its words / Chinese character pairs found there): >0.6 means it would only repeat them
  var STOP = { the: 1, a: 1, an: 1, to: 1, of: 1, and: 1, or: 1, is: 1, in: 1, on: 1, for: 1, it: 1, so: 1, be: 1, at: 1, by: 1 };
  function pairs(x) {                     // words for Latin text, character pairs for Chinese, numbers as they are
    var s = String(x || "").toLowerCase(), g = {}, m, re = /[a-z0-9]+|[\u3400-\u9fff]+/g;
    while ((m = re.exec(s))) {
      var w = m[0];
      if (/^[\u3400-\u9fff]/.test(w)) { if (w.length === 1) g[w] = 1; for (var k = 0; k < w.length - 1; k++) g[w.substr(k, 2)] = 1; }
      else if (!STOP[w]) g[w] = 1;
    }
    return g;
  }
  function coverage(text, others) {
    var A = pairs(text), keys = Object.keys(A), U = {}; if (!keys.length) return 0;
    others.forEach(function (o) { var B = pairs(o); for (var key in B) U[key] = 1; });
    return keys.filter(function (key) { return U[key]; }).length / keys.length;
  }
  var SYSNOTE = /\u770b\u677f|dashboard|\bcron\b|\bworker\b|actions? ?\d|\u90ae\u7bb1\u5b88\u671b|heartbeat/i;     // Muse's own housekeeping notes are not where you left off
  // the thread's stages as a stepper: where this stands in the whole journey, and what comes next
  function stageBar(t) {
    var el = document.getElementById("f-stage"), st = t.stages || [], i = st.indexOf(t.stage); el.textContent = "";
    if (!st.length || i < 0) { el.appendChild(h("span", "st-label", t.stage || "Focus")); return; }
    var dots = h("span", "dots");
    st.forEach(function (x, k) { dots.appendChild(h("i", k < i ? "on" : k === i ? "cur" : "")); });
    add(el, dots, h("span", "st-name", t.stage), h("span", "st-count", "stage " + (i + 1) + " of " + st.length), i + 1 < st.length ? h("span", "st-next", "next · " + st[i + 1]) : null);
  }
  function dayText(x, n) {
    var lab = dayKey(x.ts) === dayKey(n) ? "Today" : dayKey(x.ts) === dayKey(n + DAY) ? "Tomorrow" : parts(x.ts, { month: "short", day: "numeric" });
    if (!x.dateOnly && hhmm(x.ts) !== "23:59") lab += " " + hhmm(x.ts);                              // "end of day" deadlines don't need a clock time
    var left = (x.ts - n) / DAY;
    if (x.due && x.state !== "done" && left > 0 && left < 14) lab += " · " + (left >= 2 ? Math.round(left) + "d" : span(x.ts - n).trim());   // a deadline also says how far off it is
    return lab;
  }
  function chkRow(x, isCur, n) {
    var li = h("li", "chk-row " + x.state + (isCur ? " cur" : "")), body = h("span", "body");
    var mark = h("span", "box", x.state === "done" ? "✓" : x.state === "wait" ? "⋯" : x.state === "block" ? "!" : "");
    body.appendChild(rich(h("span", "tx"), x.title));
    if (isCur && x.note) body.appendChild(rich(h("span", "nt"), line(x.note)));
    var meta = x.state === "wait" ? "waiting" : x.state === "block" ? "blocked" : x.live ? "now" : x.ts ? dayText(x, n) : "";
    var soon = x.state !== "done" && x.ts && x.ts > n - DAY && x.ts - n < DAY;
    add(li, mark, body, h("span", "meta" + (soon || x.live ? " soon" : "") + (x.state === "block" ? " amber" : ""), meta));
    return li;
  }
  function section(title, node) { var s = h("div", "blk"); add(s, h("h3", null, title), node); return s; }
  function focusView(n, t, auto) {
    var f = S.focus && S.focus.project === t.id ? S.focus : null;                               // Muse's recommendation, only if it is about this very thread
    var proj = S.projects.filter(function (p) { return p.thread === t.id && vis(p); })[0];
    var qs = S.queue.filter(function (q) { return vis(q) && q.thread === t.id && !closed(q); });
    function task(id) { return id ? qs.filter(function (q) { return q.id === id; })[0] : null; }
    var picked = task(S.wall && S.wall.task);                                                    // what the human chose beats what Muse recommends
    var hue = HUE[t.area] || HUE.research, fm = document.getElementById("focus-main");
    fm.style.setProperty("--c1", hue[0]); fm.style.setProperty("--c2", hue[1]); fm.style.setProperty("--c3", hue[2]);
    show("f-area", AREA[t.area] || "Focus", true);
    var at = document.getElementById("f-auto");                                                  // an automatic switch always says why, so it is never mistaken for your own choice
    at.hidden = !auto; at.textContent = auto ? "AUTO \u00b7 " + auto.event.title + " \u00b7 " + (auto.start <= n ? "now" : "starts in " + span(auto.start - n).trim()) : "";
    stageBar(t);
    // identity (the stable thread) vs the changing focus underneath it
    var title = document.getElementById("f-title"); rich(title, t.title || t.id); title.className = /[\u3000-\u9fff\uff00-\uffef]/.test(t.title || "") ? "cjk" : "";
    var next = t.next_step || (proj && proj.next_step);
    var open = qs.filter(function (x) { return x.status !== "waiting" && x.status !== "blocked"; });
    function rank(x) { return x.plan_state === "overdue" ? 0 : x.plan_state === "today" ? 1 : x.plan_state === "tomorrow" ? 3 : 2; }
    open.sort(function (a, c) { return rank(a) - rank(c) || pr(a.priority) - pr(c.priority) || (a.order || 99) - (c.order || 99); });
    var soon = open[0] && (open[0].plan_state === "today" || open[0].plan_state === "overdue") ? open[0] : null;    // a far-off planned task is not "now"
    var act = picked || task(f && f.task) || soon || (!next ? open[0] : null) || null, segs = !act && next ? splitTop(String(next)) : [], actText = act ? act.title : (segs[0] || "");
    var sub = f ? f.title : picked ? picked.title : "";
    if (sub && coverage(sub, [actText]) > 0.6) sub = "";                                           // the same thing twice reads as noise: keep the action
    var lead = f && f.reason && sub && coverage(f.reason, [sub, actText, t.title]) <= 0.6 ? f.reason : "";
    show("f-sub", sub);
    show("f-lead", lead);
    // the primary action: a linked task if there is one, else the thread's own next step
    var now = document.getElementById("f-now"); now.hidden = !actText;
    now.setAttribute("data-kind", act ? "task" : "next_step"); now.setAttribute("data-ref", act ? "queue:" + act.id : "threads:" + t.id);
    show("f-act", actText); now.querySelector(".lab span").textContent = act ? "Do this now" : "Next step";         // a recorded next step is not an instruction: say what it is
    var weight = actText.length + (actText.match(/[\u3000-\u9fff\uff00-\uffef]/g) || []).length;                    // CJK is about twice as wide: shrink long text instead of cutting it
    document.getElementById("f-act").style.fontSize = (weight > 150 ? 34 : weight > 90 ? 42 : 52) + "px";
    var why = document.getElementById("f-why"); why.textContent = "";
    if (!act) segs.slice(1, 3).forEach(function (sx) { why.appendChild(h("span", "then", sx)); });          // the steps recorded after it, quietly
    if (act) {
      if (act.priority && act.priority !== "unknown") why.appendChild(h("span", null, act.priority.toUpperCase()));
      if (act.plan_state === "today") why.appendChild(h("span", null, "planned today")); else if (act.plan_state === "tomorrow") why.appendChild(h("span", null, "planned tomorrow")); else if (act.plan_state === "overdue") why.appendChild(h("span", "red", "planned earlier"));
      if (act.note) why.appendChild(h("span", null, line(act.note)));
    }
    // right side: ONE checklist of everything recorded for this thread (its tasks, deadlines and sessions), then the decisions behind it
    var side = document.getElementById("f-side"); side.textContent = "";
    var items = [];
    S.queue.forEach(function (q) {
      if (!vis(q) || q.thread !== t.id || q.status === "dropped") return;
      items.push({ key: "q:" + q.id, title: q.title, ts: q.planned_for ? Date.parse(q.planned_for + "T12:00:00") / 1000 : null, dateOnly: true, note: q.note, pri: q.priority, order: q.order,
                   state: q.status === "done" ? "done" : q.status === "waiting" ? "wait" : q.status === "blocked" ? "block" : "open", doneAt: q.status === "done" ? Date.parse(q.updated_at) / 1000 : null });
    });
    S.deadlines.forEach(function (d) {
      if (!vis(d) || d.thread !== t.id || d.status === "dropped" || !d.when_ts) return;
      items.push({ key: "d:" + d.id, title: d.title, ts: d.when_ts, dateOnly: String(d.due).length === 10, due: true, state: d.status === "done" ? "done" : "open", doneAt: d.status === "done" ? d.when_ts : null });
    });
    S.schedule.forEach(function (e) {
      if (!vis(e) || e.thread !== t.id || e.status === "cancelled" || e.attendance === "not_going" || !e.when_ts) return;
      var end = e.end ? Date.parse(e.end) / 1000 : e.when_ts + 3600;
      items.push({ key: "e:" + e.id, title: e.title, ts: e.when_ts, state: end < n ? "done" : "open", live: e.when_ts <= n && end > n, doneAt: end < n ? end : null });
    });
    var done = items.filter(function (x) { return x.state === "done"; }).sort(function (a, c) { return (a.doneAt || a.ts || 0) - (c.doneAt || c.ts || 0); });
    var todo = items.filter(function (x) { return x.state !== "done"; }).sort(function (a, c) {
      var A = a.ts == null ? Infinity : a.ts, C = c.ts == null ? Infinity : c.ts;
      return (A - C) || pr(a.pri) - pr(c.pri) || (a.order || 99) - (c.order || 99);
    });
    var cur = (act && todo.filter(function (x) { return x.key === "q:" + act.id; })[0]) || todo.filter(function (x) { return x.state === "open"; })[0] || null;
    if (items.length) {
      var box = h("div", "chk"), head = h("div", "chk-head"), bar = h("div", "chk-bar"), fillb = h("i"), list = h("ul", "chk-list");
      add(head, h("h3", null, "Checklist"), h("span", "chk-count", done.length + " of " + items.length + " done"));
      fillb.style.width = Math.round(done.length / items.length * 100) + "%"; bar.appendChild(fillb);
      add(box, head, bar);
      if (proj && proj.blockers) box.appendChild(rich(h("div", "chk-blk"), proj.blockers));             // recorded word for word; what it blocks is never guessed
      if (done.length > 2) list.appendChild(h("li", "chk-row chk-more", "\u2713  " + (done.length - 2) + " earlier steps done"));
      done.slice(-2).concat(todo).forEach(function (x) { list.appendChild(chkRow(x, x === cur, n)); });
      box.appendChild(list); side.appendChild(box);
    }
    var dec = [];
    S.journal.forEach(function (e) { if (e.thread === t.id && e.kind === "decision") dec.push({ ts: Date.parse(e.ts) / 1000, text: line(e.message), by: "Muse" }); });
    S.inbox.forEach(function (i) {
      if (i.thread !== t.id || !vis(i) || i.sensitive || (i.status !== "resolved" && i.status !== "confirmed" && i.status !== "declined")) return;
      dec.push({ ts: Date.parse((i.human && i.human.at) || i.updated_at) / 1000, text: (i.title || "") + (i.choice ? " \u2192 " + i.choice : i.status === "confirmed" ? " \u2014 confirmed" : " \u2014 declined"), by: "you" });
    });
    dec = dec.filter(function (d) { return d.text && !isNaN(d.ts); }).sort(function (a, c) { return c.ts - a.ts || (a.by === "you" ? -1 : 0) - (c.by === "you" ? -1 : 0); }).slice(0, 2);   // newest first; at the same moment the human's own decision comes first
    if (dec.length) {
      var ul = h("ul", "dec");
      dec.forEach(function (d) { var li = h("li"); add(li, h("span", "ck", "\u2713"), rich(h("span", "tx"), d.text), h("span", "d", parts(d.ts, { month: "short", day: "numeric" }) + " \u00b7 " + d.by)); ul.appendChild(li); });
      side.appendChild(section("Decided", ul));
    }
    if (!items.length) {                                                                          // no checklist: the recorded summary and blockers carry the state instead
      if (proj && proj.blockers) { var bx = h("div", "blocked"); bx.appendChild(rich(h("div", "b"), proj.blockers)); side.appendChild(section("Blocked by", bx)); }
      var stand = (t.summary || (proj && proj.progress) || "").replace(/\n{2,}/g, "\n");
      if (stand) side.appendChild(section("Where it stands", rich(h("div", "stand"), stand)));
    }
    // fit: shorten the checklist from its far end first (the current step and three rows always stay), then the decisions, then whole sections
    function over() { return side.scrollHeight > side.clientHeight + 1; }
    var cl = side.querySelector(".chk-list");
    if (cl && over()) {
      var rows = [].slice.call(cl.querySelectorAll(".chk-row:not(.chk-more)")), more = h("li", "chk-row chk-more"), cut = 0;
      cl.appendChild(more);
      for (var k = rows.length - 1; k >= 0 && over() && rows.length - cut > 3; k--) {
        if (rows[k].className.indexOf(" cur") >= 0) continue;
        cl.removeChild(rows[k]); cut++; more.textContent = "+" + cut + " more";
      }
      if (!cut) cl.removeChild(more);
    }
    var du = side.querySelector(".dec");
    while (du && over() && du.children.length > 1) du.removeChild(du.lastChild);
    while (over() && side.childNodes.length > 1) side.removeChild(side.lastChild);
    // continuity: the latest note on this thread, unless it is housekeeping or only repeats what is already on screen
    var shownText = [t.title, sub, lead, actText].concat(items.map(function (x) { return x.title; }), dec.map(function (d) { return d.text; }));
    var last = S.journal.filter(function (e) { return e.thread === t.id && !SYSNOTE.test(e.message); })[0], rs = document.getElementById("f-resume");
    if (last && coverage(line(last.message), shownText) > 0.7) last = null;
    rs.hidden = !last; rs.textContent = "";
    if (last) add(rs, h("b", null, "Where you left off"), rich(h("span"), when(Date.parse(last.ts) / 1000, n) + " \u2014 " + line(last.message)));
    // the one place something may break in, and an honest status line
    var u = urgentList(n), up = document.getElementById("f-urgent");
    up.hidden = !u.length; up.textContent = u.length ? u[0].txt + (u.length > 1 ? "   \u00b7   +" + (u.length - 1) + " more" : "") : "";
    var calm = document.getElementById("f-calm"), m = S.muse || {}; calm.textContent = ""; calm.className = "calm";
    if (lost) { calm.classList.add("red"); add(calm, h("i"), document.createTextNode("Connection lost — showing the last data")); }
    else if (m.freshness !== "fresh") { calm.classList.add("amber"); add(calm, h("i"), document.createTextNode(m.age_seconds ? "Muse last updated " + span(m.age_seconds) + " ago — not checked recently" : "Muse has not reported yet")); }
    else if (!u.length) add(calm, h("i"), document.createTextNode("Nothing urgent elsewhere · checked " + hhmm(lastOk || n)));
    // size the title to its room: the biggest size that fits (nothing cut, nothing wider than the column), then prefer fewer lines
    // when it still reads big (one line down to 104px, two lines down to 88px)
    var hero = document.getElementById("f-hero"), L = title.textContent.length, size = L <= 16 ? 146 : L <= 26 ? 124 : L <= 40 ? 100 : 80;
    function put(s) { size = s; title.style.fontSize = s + "px"; }
    function fits() { return hero.scrollHeight <= hero.clientHeight + 1 && title.scrollWidth <= title.clientWidth + 1; }
    function lines() { return Math.round((title.getBoundingClientRect().height - 0.12 * size) / (0.98 * size)); }
    put(size); while (!fits() && size > 48) put(size - 6);
    var base = size, chosen = base;
    pick: for (var pass = 0; pass < 2; pass++) {
      for (var s = base; s >= (pass ? 88 : 104); s -= 4) { put(s); if (lines() <= pass + 1 && fits()) { chosen = s; break pick; } }
    }
    put(chosen);
  }

  function render() {
    var n = nowS(), tg = target(n), wt = tg && tg.t;
    setMode(!!wt);                                                 // before anything is measured: a hidden panel has no height
    renderProposals(n, !!wt);
    renderHeader();
    computePanel();                                                // first: its height decides how many rows the panels above it can keep
    var needs = needsPanel(), evs = events(n);
    focusPanel(n); todayPanel(evs, n);
    var dl = deadlinesPanel(n), tasks = tasksPanel();
    waitingPanel(); weekPanel(evs, n); papersPanel();
    var tk = dayKey(n);
    agePanels(n);
    renderCounts(dl, tasks, evs.filter(function (e) { return dayKey(e.when_ts) === tk; }).length, needs.length);
    if (wt) focusView(n, wt, tg.auto);
    document.getElementById("screen").classList.toggle("dim", lost);
  }

  // ---------- 1920x1080 stage, scaled if the window differs ----------
  function fit() {
    var s = Math.min(window.innerWidth / 1920, window.innerHeight / 1080), el = document.getElementById("screen");
    el.style.transform = s === 1 ? "" : "scale(" + s + ")";
  }

  // ---------- polling ----------
  var busy = false;
  function poll() {
    if (busy) return; busy = true;
    var ctl = new AbortController(), to = setTimeout(function () { ctl.abort(); }, 8000);
    fetch("/api/state", { cache: "no-store", signal: ctl.signal })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) { S = d; lost = false; lastOk = Date.now() / 1000; render(); })
      .catch(function () { lost = true; if (S) render(); else document.getElementById("pulse-text").textContent = "Cannot reach the dashboard"; })
      .then(function () { clearTimeout(to); busy = false; });
  }
  setInterval(poll, POLL_MS);
  setInterval(function () { if (S) { renderHeader(); } }, 1000);
  // a long-running kiosk picks up a new frontend release by reloading once a day, around 04:00 local time
  setInterval(function () {
    var d = new Date();
    if (d.getHours() === 4 && d.getMinutes() < 2 && Date.now() - loadedAt > 3600000) window.location.reload();
  }, 30000);
  // A wall display runs for days. Once a minute it fetches its own three files and reloads as soon as any of them changed on the server,
  // so a frontend deploy shows up by itself (the 04:00 reload above stays as a safety net). A failed or partial fetch changes nothing.
  // `?vcheck=<ms>` shortens the interval (used by the deploy gate only).
  var VERSION_MS = Math.max(1000, +(/[?&]vcheck=(\d+)/.exec(window.location.search) || [])[1] || 60000), VERSION_FILES = ["/static/monitor.html", "/static/monitor.css", "/static/monitor.js"], versionKey = null;
  function hash(str) { var x = 5381; for (var i = 0; i < str.length; i++) x = ((x << 5) + x + str.charCodeAt(i)) | 0; return x; }
  function fetchVersion() {
    return Promise.all(VERSION_FILES.map(function (f) {
      return fetch(f, { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); }).then(function (t) { return t.length + ":" + hash(t); });
    })).then(function (a) { return a.join("|"); });
  }
  fetchVersion().then(function (k) { versionKey = k; }).catch(function () {});
  setInterval(function () {
    fetchVersion().then(function (k) { if (versionKey === null) versionKey = k; else if (k !== versionKey) window.location.reload(); }).catch(function () {});
  }, VERSION_MS);
  window.addEventListener("resize", fit);
  fit(); poll();
})();
