/* Protected lecture reader (backend-owned; NOT part of the editable frontend sandbox).
 * Reads /api/lectures with the human token that actions.js holds, and draws it with DOM nodes only:
 * lecture text and summaries are NEVER put into innerHTML, so nothing written inside a transcript can run or change the page.
 * Loaded on demand by app.js when the Lectures view is opened. */
(function () {
  "use strict";
  var box = null, seq = 0;

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null && text !== "") e.textContent = String(text);
    return e;
  }
  function add(p) { for (var i = 1; i < arguments.length; i++) if (arguments[i]) p.appendChild(arguments[i]); return p; }
  function size(n) { return n >= 10000 ? Math.round(n / 1000) + "k chars" : n >= 1000 ? (n / 1000).toFixed(1) + "k chars" : n + " chars"; }
  function oneLine(s, n) { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n) + "…" : s; }
  function when(iso) { return String(iso || "").replace("T", " ").slice(0, 16); }

  // ---------- a small Markdown renderer: headings, lists, tables, code, bold, italic, links (http/https only), built from DOM nodes ----------
  var INLINE = /`([^`]+)`|\*\*([^*]+)\*\*|\*([^*\n]+)\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
  function inline(parent, s) {
    var last = 0, m; INLINE.lastIndex = 0;
    while ((m = INLINE.exec(s))) {
      if (m.index > last) parent.appendChild(document.createTextNode(s.slice(last, m.index)));
      if (m[1] !== undefined) parent.appendChild(h("code", "", m[1]));
      else if (m[2] !== undefined) parent.appendChild(h("strong", "", m[2]));
      else if (m[3] !== undefined) parent.appendChild(h("em", "", m[3]));
      else { var a = h("a", "", m[4]); a.href = m[5]; a.target = "_blank"; a.rel = "noopener noreferrer"; parent.appendChild(a); }
      last = m.index + m[0].length;
    }
    if (last < s.length) parent.appendChild(document.createTextNode(s.slice(last)));
  }
  function cells(line) { return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(function (c) { return c.trim(); }); }
  function markdown(text) {
    var root = h("div", "lec-md"), lines = String(text || "").replace(/\r/g, "").split("\n"), i = 0, buf = [], m;
    function flush() { if (!buf.length) return; var p = h("p"); inline(p, buf.join(" ")); root.appendChild(p); buf = []; }
    while (i < lines.length) {
      var ln = lines[i];
      if (/^\s*$/.test(ln)) { flush(); i++; continue; }
      if (/^```/.test(ln)) { flush(); var code = []; i++; while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]); i++; root.appendChild(add(h("pre"), h("code", "", code.join("\n")))); continue; }
      if ((m = /^(#{1,4})\s+(.*)$/.exec(ln))) { flush(); var hd = h("h" + (m[1].length + 2)); inline(hd, m[2]); root.appendChild(hd); i++; continue; }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(ln)) { flush(); root.appendChild(h("hr")); i++; continue; }
      if (/^\s*[-*]\s+/.test(ln) || /^\s*\d+[.)]\s+/.test(ln)) {
        flush(); var ord = /^\s*\d+[.)]\s+/.test(ln), list = h(ord ? "ol" : "ul"), re = ord ? /^\s*\d+[.)]\s+/ : /^\s*[-*]\s+/;
        while (i < lines.length && re.test(lines[i])) { var li = h("li"); inline(li, lines[i].replace(/^\s*([-*]|\d+[.)])\s+/, "")); list.appendChild(li); i++; }
        root.appendChild(list); continue;
      }
      if (/^\s*\|.*\|\s*$/.test(ln) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        flush(); var tb = h("table"), th = h("tr"), body = h("tbody");
        cells(ln).forEach(function (c) { var x = h("th"); inline(x, c); th.appendChild(x); });
        tb.appendChild(add(h("thead"), th)); i += 2;
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { var tr = h("tr"); cells(lines[i]).forEach(function (c) { var x = h("td"); inline(x, c); tr.appendChild(x); }); body.appendChild(tr); i++; }
        tb.appendChild(body); root.appendChild(add(h("div", "lec-table"), tb)); continue;
      }
      buf.push(ln.trim()); i++;
    }
    flush();
    return root;
  }

  // ---------- transcript text: plain paragraphs (a Whisper transcript is often one block), never interpreted as markup ----------
  function chunks(text) {
    var out = [];
    String(text || "").replace(/\r/g, "").split(/\n{2,}/).forEach(function (blk) {
      blk = blk.trim(); if (!blk) return;
      if (blk.length <= 700) { out.push(blk); return; }
      var cur = "";
      blk.replace(/([.!?。！？])\s+/g, "$1\u0001").split("\u0001").forEach(function (s) {
        if (cur && (cur + " " + s).length > 600) { out.push(cur); cur = s; } else cur = cur ? cur + " " + s : s;
      });
      if (cur) out.push(cur);
    });
    return out;
  }
  function esc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
  function highlight(scope, q) {
    var n = 0, re = q ? new RegExp(esc(q), "gi") : null;
    [].forEach.call(scope.querySelectorAll(".lec-text p"), function (p) {
      var raw = p._raw, pos = 0, m; p.textContent = "";
      if (!re) { p.textContent = raw; return; }
      re.lastIndex = 0;
      while ((m = re.exec(raw))) {
        if (!m[0]) { re.lastIndex++; continue; }
        if (m.index > pos) p.appendChild(document.createTextNode(raw.slice(pos, m.index)));
        p.appendChild(h("mark", "", m[0])); n++; pos = m.index + m[0].length;
      }
      if (pos < raw.length) p.appendChild(document.createTextNode(raw.slice(pos)));
    });
    return n;
  }

  // ---------- views ----------
  function draw(node) { box.textContent = ""; box.appendChild(node); }
  function note(msg, button) {
    var w = h("div", "lec-empty", msg);
    if (button) { var b = h("button", "lec-btn", button.label); b.type = "button"; b.addEventListener("click", button.run); w.appendChild(document.createElement("br")); w.appendChild(b); }
    return w;
  }
  function listing(o) {
    var wrap = h("div", "lec-list");
    if (!o.courses.length && !o.unfiled.length) return note("No lectures yet. They show up here after your transcription tool finishes a recording and Muse files it.");
    o.courses.forEach(function (c) {
      var sec = h("div", "lec-course"); add(sec, h("h3", "", c.label), h("span", "lec-count", c.sessions.length + (c.sessions.length === 1 ? " class" : " classes")));
      c.sessions.forEach(function (s) {
        var a = h("a", "lec-row"); a.href = "#lecture=" + encodeURIComponent(s.id);
        add(a, h("span", "lec-d", s.session_date), h("span", "lec-s" + (s.summary ? "" : " none"), s.summary ? oneLine(s.summary, 160) : "(no summary yet)"), h("span", "lec-m", (s.parts > 1 ? s.parts + " parts · " : "") + size(s.chars)));
        sec.appendChild(a);
      });
      wrap.appendChild(sec);
    });
    if (o.unfiled.length) {
      var u = h("div", "lec-course unfiled"); add(u, h("h3", "", "Waiting to be filed"), h("span", "lec-count", String(o.unfiled.length)));
      o.unfiled.forEach(function (t) {
        var a = h("a", "lec-row"); a.href = "#lecture=" + encodeURIComponent(t.id);
        add(a, h("span", "lec-d", when(t.recorded_at).slice(0, 10)), h("span", "lec-s none", t.name), h("span", "lec-m", size(t.chars))); u.appendChild(a);
      });
      wrap.appendChild(u);
    }
    return wrap;
  }
  function reader(d) {
    var wrap = h("div", "lec-reader"), back = h("a", "lec-back", "← Lectures"); back.href = "#lectures";
    var parts = d.parts && d.parts.length ? d.parts : [{ name: d.name, recorded_at: d.recorded_at, text: d.text, chars: d.chars }];
    var total = parts.reduce(function (n, p) { return n + (p.chars || 0); }, 0);
    add(wrap, back, h("h3", "lec-title", d.label ? d.label + " · " + d.session_date : "Not filed yet · " + d.name));
    add(wrap, add(h("div", "lec-meta"), h("span", "", "Recorded " + when(d.recorded_at) + " (" + String(d.basis || "").replace(/_/g, " ") + ")"), h("span", "", size(total)),
                  parts.length > 1 ? h("span", "", parts.length + " parts, merged") : null, d.kind && d.kind !== "class" ? h("span", "", d.kind) : null));
    var find = h("div", "lec-find"), inp = h("input", "lec-input"), cnt = h("span", "lec-hits"), prev = h("button", "lec-btn", "↑"), next = h("button", "lec-btn", "↓");
    inp.type = "search"; inp.placeholder = "Find in this class"; inp.setAttribute("aria-label", "Find in this class"); prev.type = next.type = "button";
    add(find, inp, cnt, prev, next); wrap.appendChild(find);
    add(wrap, h("h4", "lec-h", "Summary"), d.summary ? markdown(d.summary) : h("p", "lec-none", "(no summary yet)"));
    parts.forEach(function (p, k) {
      add(wrap, h("h4", "lec-h", parts.length > 1 ? "Part " + (k + 1) + " of " + parts.length + " · " + p.name + " · " + when(p.recorded_at) : "Transcript"));
      var t = h("div", "lec-text");
      chunks(p.text).forEach(function (c) { var el = h("p"); el._raw = c; el.textContent = c; t.appendChild(el); });
      wrap.appendChild(t);
    });
    var hits = [], cur = -1, timer = null;
    function focusHit(k) {
      if (!hits.length) return;
      if (hits[cur]) hits[cur].classList.remove("cur");
      cur = (k + hits.length) % hits.length; hits[cur].classList.add("cur"); hits[cur].scrollIntoView({ block: "center" });
      cnt.textContent = (cur + 1) + " / " + hits.length;
    }
    function run() {
      var n = highlight(wrap, inp.value); hits = [].slice.call(wrap.querySelectorAll("mark")); cur = -1;
      cnt.textContent = inp.value ? (n ? n + " found" : "none") : ""; if (n) focusHit(0);
    }
    inp.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(run, 180); });
    inp.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); focusHit(cur + (e.shiftKey ? -1 : 1)); } });
    next.addEventListener("click", function () { focusHit(cur + 1); }); prev.addEventListener("click", function () { focusHit(cur - 1); });
    return wrap;
  }

  function load(path, ok) {
    var mine = ++seq;
    function go() {
      draw(h("div", "lec-empty", "Loading…"));
      window.MuseActions.get(path).then(function (d) { if (mine === seq) ok(d); }, function (e) {
        if (mine !== seq) return;
        var code = e && e.status;
        draw(note(code === 404 ? "That class was not found." : code === 503 ? "The server has no human token configured, so lectures cannot be read." : "Could not load the lectures (" + (code || "network") + ").", { label: "Try again", run: go }));
      });
    }
    if (!window.MuseActions || !window.MuseActions.hasToken()) {
      draw(note("Lecture text is private. Enter your token once on this device to read it.", { label: "Enter token", run: go }));
      return;
    }
    go();
  }

  window.MuseLectures = {
    version: 1,
    show: function (el, hash) {
      box = el;
      var m = /^#lecture=(.+)$/.exec(hash || "");
      if (m) load("/api/lectures/" + encodeURIComponent(decodeURIComponent(m[1])), function (d) { draw(reader(d)); window.scrollTo(0, 0); });
      else load("/api/lectures", function (o) { draw(listing(o)); });
    }
  };
})();
