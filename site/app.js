/* about-me — renders window.PROFILE (built by `python3 -m collector profile`). Aggregates only. */
(function () {
  "use strict";
  var P = window.PROFILE;
  var $ = function (id) { return document.getElementById(id); };
  var NS = "http://www.w3.org/2000/svg";
  var nf = new Intl.NumberFormat("fr-FR");
  var n = function (v) { return nf.format(Math.round(v || 0)); };
  var monthFmt = new Intl.DateTimeFormat("fr-FR", { month: "short", year: "numeric", timeZone: "UTC" });
  var monthShort = new Intl.DateTimeFormat("fr-FR", { month: "short", timeZone: "UTC" });
  var dayFmt = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  var mDate = function (m) { return new Date(Date.UTC(+m.slice(0, 4), +m.slice(5, 7) - 1, 1)); };
  var mLabel = function (m) { return monthFmt.format(mDate(m)); };
  var plural = function (v, one, many) { return n(v) + " " + (Math.round(v) === 1 ? one : many); };
  function el(tag, attrs, parent, svg) {
    var e = svg ? document.createElementNS(NS, tag) : document.createElement(tag);
    for (var k in attrs || {}) {
      if (k === "text") e.textContent = attrs[k];
      else if (k === "html") e.innerHTML = attrs[k];
      else e.setAttribute(k, attrs[k]);
    }
    if (parent) parent.appendChild(e);
    return e;
  }
  function pair(dl, k, v) {
    var d = el("div", {}, dl);
    el("dt", { text: k }, d);
    el("dd", { text: v }, d);
  }
  function table(head, rows) {
    var wrap = el("div", { class: "scroll" });
    var t = el("table", {}, wrap);
    var tr = el("tr", {}, el("thead", {}, t));
    head.forEach(function (h) { el("th", { scope: "col", text: h }, tr); });
    var tb = el("tbody", {}, t);
    rows.forEach(function (r) {
      var row = el("tr", {}, tb);
      r.forEach(function (c, i) { el(i ? "td" : "th", i ? { text: c } : { scope: "row", text: c }, row); });
    });
    return wrap;
  }

  if (!P) {
    $("main").innerHTML = '<p class="empty">Aucune donnée : lancez <code>python3 -m collector profile</code>, puis rouvrez la page générée dans le dossier de données.</p>';
    return;
  }
  var T = P.totals || {};
  var person = P.person || {};
  document.title = (person.name || "about-me") + " — trace d'activité";
  $("who").textContent = person.name || person.handle || "about-me";
  $("name").textContent = person.name || person.handle || "about-me";
  var agentPrompts = (T.claude_prompts || 0) + (T.codex_prompts || 0);
  $("lede").textContent = person.headline ||
    ("Je construis des outils système : traceurs, noyaux, bancs de mesure. " +
     (((P.time || {}).school || {}).hours ? n(P.time.school.hours) + " heures sur le campus de 42, " : "") +
     (((P.time || {}).videos || {}).hours_mid ? "environ " + n(P.time.videos.hours_mid) + " heures de vidéos techniques, " : "") +
     plural(T.commits, "commit", "commits") + " sur " + plural(T.projects, "projet", "projets") + " depuis juillet 2026. Tout ce qui suit est mesuré à partir de mes propres historiques.");

  /* ------------------------------------------------------------------ trace (hero) */
  var ALL = P.months || [];
  /* start at the first month where one lane reaches 3 % of its own maximum (older months are near-empty noise) */
  var laneVals = [function (m) { return m.commits; }, function (m) { return m.agent_prompts + m.chat_prompts; },
                  function (m) { return m.videos_technical + m.docs_visits; }];
  var laneMax = laneVals.map(function (f) { return Math.max.apply(null, ALL.map(f).concat([1])); });
  var start = ALL.findIndex(function (m) { return laneVals.some(function (f, i) { return f(m) >= laneMax[i] * 0.03; }); });
  var M = ALL.slice(Math.max(start, 0));
  var lanes = [
    { key: "code", name: "Code", unit: "commits", cls: "bar-code", v: function (m) { return m.commits; },
      parts: function (m) { return plural(m.commits, "commit", "commits"); } },
    { key: "agents", name: "Agents IA", unit: "prompts", cls: "bar-agents", v: function (m) { return m.agent_prompts + m.chat_prompts; },
      parts: function (m) { return n(m.agent_prompts + m.chat_prompts) + " prompts (" + n(m.agent_prompts) + " agents de code, " + n(m.chat_prompts) + " assistants web)"; } },
    { key: "learn", name: "Apprentissage", unit: "lectures", cls: "bar-learn", v: function (m) { return m.videos_technical + m.docs_visits; },
      parts: function (m) { return n(m.videos_technical + m.docs_visits) + " lectures techniques (" + n(m.videos_technical) + " vidéos, " + n(m.docs_visits) + " pages de doc)"; } }
  ];
  var W = 1200, LEFT = 132, LH = 64, GAP = 26, TOP = 4, AX = 30;
  var H = TOP + lanes.length * (LH + GAP) + AX;
  var step = (W - LEFT) / Math.max(M.length, 1);
  var svg = el("svg", { viewBox: "0 0 " + W + " " + H, "aria-hidden": "true", focusable: "false" }, $("trace-body"), true);
  var cursor = el("rect", { class: "cursor", x: LEFT, y: 0, width: step, height: H - AX + 6, opacity: 0 }, svg, true);
  var bars = [];
  lanes.forEach(function (ln, li) {
    var base = TOP + li * (LH + GAP) + LH;
    var max = Math.max.apply(null, M.map(ln.v).concat([1]));
    el("text", { class: "lane-label", x: 0, y: base - LH + 14, text: ln.name }, svg, true);
    el("text", { class: "lane-max", x: 0, y: base - LH + 31, text: "max " + n(max) + " " + ln.unit }, svg, true);
    el("line", { class: "lane-base", x1: LEFT, x2: W, y1: base + 0.5, y2: base + 0.5 }, svg, true);
    M.forEach(function (m, i) {
      var v = ln.v(m);
      if (!v) return;
      var h = Math.max(2, (v / max) * LH);
      var r = el("rect", { class: ln.cls, x: LEFT + i * step + step * 0.14, y: base - h, width: step * 0.72, height: h }, svg, true);
      r.dataset.lane = li;
      bars.push(r);
    });
  });
  var axis = el("g", { class: "axis" }, svg, true);
  var axY = H - AX + 18;
  M.forEach(function (m, i) {
    var first = i === 0, jan = m.month.slice(5) === "01";
    if (first || jan || i === M.length - 1 || (M.length <= 14 && i % 2 === 0)) {
      el("line", { x1: LEFT + i * step + 0.5, x2: LEFT + i * step + 0.5, y1: H - AX + 2, y2: H - AX + 7 }, axis, true);
      el("text", { x: LEFT + i * step, y: axY, text: (jan || first) ? m.month.slice(0, 4) : monthShort.format(mDate(m.month)) }, axis, true);
    }
  });
  if (M.length) $("trace-range").textContent = mLabel(M[0].month) + " à " + mLabel(M[M.length - 1].month);
  var cur = -1;
  function setCursor(i) {
    if (!M.length) return;
    cur = Math.max(0, Math.min(M.length - 1, i));
    cursor.setAttribute("x", LEFT + cur * step);
    cursor.setAttribute("opacity", 0.55);
    var m = M[cur];
    $("readout").innerHTML = "";
    el("b", { text: mLabel(m.month) }, $("readout"));
    $("readout").appendChild(document.createTextNode(" : " + lanes.map(function (ln) { return ln.parts(m); }).join(" · ")));
  }
  var body = $("trace-body");
  body.addEventListener("pointermove", function (e) {
    var r = svg.getBoundingClientRect();
    var x = (e.clientX - r.left) / r.width * W;
    if (x >= LEFT) setCursor(Math.floor((x - LEFT) / step));
  });
  body.addEventListener("keydown", function (e) {
    var k = { ArrowLeft: -1, ArrowRight: 1, Home: -1e9, End: 1e9 }[e.key];
    if (k === undefined) return;
    e.preventDefault();
    setCursor(cur < 0 ? M.length - 1 : cur + k);
  });
  body.addEventListener("focus", function () { if (cur < 0) setCursor(M.length - 1); });
  var peak = M.reduce(function (b, m, i) { return m.commits > M[b].commits ? i : b; }, 0);
  $("trace-table").appendChild(table(["Mois", "Commits", "Prompts agents", "Prompts web", "Vidéos tech.", "Pages de doc"],
    M.map(function (m) { return [mLabel(m.month), n(m.commits), n(m.agent_prompts), n(m.chat_prompts), n(m.videos_technical), n(m.docs_visits)]; })));

  /* ------------------------------------------------------------------ time invested */
  var TI = P.time || {}, SC = TI.school || {}, VI = TI.videos || {};
  var ledger = $("ledger");
  function ledgerRow(label, big, unit, note) {
    var d = el("div", {}, ledger);
    el("dt", { text: label }, d);
    var dd = el("dd", {}, d);
    var h = el("span", { class: "h", text: big }, dd);
    el("small", { text: " " + unit }, h);
    if (note) el("span", { class: "note", text: note }, dd);
  }
  if (SC.hours) ledgerRow("École 42, présence sur le campus", n(SC.hours), "h", n(SC.days_present) + " jours badgés, du " +
    Object.keys(SC.months)[0].replace(/(\d{4})-(\d{2})/, "$2/$1") + " au " + Object.keys(SC.months).slice(-1)[0].replace(/(\d{4})-(\d{2})/, "$2/$1"));
  if (VI.hours_mid) ledgerRow("Vidéos techniques regardées", "≈ " + n(VI.hours_mid), "h",
    "fourchette " + n(VI.hours_low) + " à " + n(VI.hours_high) + " h, sur " + n(VI.technical_views) + " vidéos");
  if (SC.hours || VI.hours_mid) ledgerRow("Total", "≈ " + n((SC.hours || 0) + (VI.hours_mid || 0)), "h",
    "hors temps de code, que l'historique ne mesure pas");
  $("heures-sum").textContent = (SC.hours ? "La présence à 42 est mesurée au badge : c'est du temps sur place, pas forcément du temps d'étude. " : "Aucune donnée de présence 42 importée. ") +
    (VI.hours_mid ? "Google ne fournit pas la durée des vidéos : le temps est estimé à partir de l'écart avec la vidéo suivante, plafonné à " + n(VI.cap_minutes) + " min." : "");
  var hm = Object.keys(SC.months || {}).concat(Object.keys(VI.months || {})).sort();
  if (hm.length) {
    var hMonths = [], c0 = mDate(hm[0]), c1 = mDate(hm[hm.length - 1]);
    for (var dd = new Date(c0); dd <= c1; dd.setUTCMonth(dd.getUTCMonth() + 1)) hMonths.push(dd.toISOString().slice(0, 7));
    var HW = 1200, HH = 260, HB = 28, HLft = 44;
    var hv = hMonths.map(function (m) { return [(SC.months || {})[m] || 0, (VI.months || {})[m] || 0]; });
    var hmax = Math.max.apply(null, hv.map(function (v) { return v[0] + v[1]; }).concat([1]));
    var tick = [25, 50, 100, 200, 250, 500].find(function (t) { return hmax / t <= 5; }) || 1000;
    var top = Math.ceil(hmax / tick) * tick;
    var hstep = (HW - HLft) / hMonths.length;
    var hsvg = el("svg", { viewBox: "0 0 " + HW + " " + (HH + HB), "aria-hidden": "true", focusable: "false" }, $("hours-chart"), true);
    for (var g = 0; g <= top; g += tick) {
      var gy = 12 + (HH - 12) - g / top * (HH - 12);
      el("line", { x1: HLft, x2: HW, y1: gy + 0.5, y2: gy + 0.5, stroke: "#b9c3ca" }, hsvg, true);
      el("text", { x: 0, y: gy + 4, text: n(g) + " h" }, hsvg, true);
    }
    var hbars = [];
    hMonths.forEach(function (m, i) {
      var x = HLft + i * hstep + hstep * 0.18, w = hstep * 0.64;
      var hs = hv[i][0] / top * (HH - 12), hvid = hv[i][1] / top * (HH - 12);
      var gr = el("g", {}, hsvg, true);
      if (hs) hbars.push(el("rect", { class: "bar-school", x: x, y: HH - hs, width: w, height: hs }, gr, true));
      if (hvid) hbars.push(el("rect", { class: "bar-video", x: x, y: HH - hs - hvid, width: w, height: hvid }, gr, true));
      el("title", { text: mLabel(m) + " : " + n(hv[i][0]) + " h à 42, ≈ " + n(hv[i][1]) + " h de vidéos" }, gr, true);
      if (i % 2 === 0 || hMonths.length < 10) el("text", { x: x, y: HH + 18, text: m.slice(5) === "01" || i === 0 ? m.slice(0, 4) : monthShort.format(mDate(m)) }, hsvg, true);
    });
    $("hours-table").appendChild(table(["Mois", "École 42 (h)", "Vidéos techniques (h, estimation)"],
      hMonths.map(function (m, i) { return [mLabel(m), n(hv[i][0]), n(hv[i][1])]; })));
  }

  /* ------------------------------------------------------------------ knowledge map */
  /* Obsidian-style graph: live force layout, every link drawn, hover lights up a notion and its
     neighbours, drag to move a notion, drag the background to pan, buttons or Ctrl+wheel to zoom.
     Non-colour cue: the solid core is the practised share, the ring around it what was only learned. */
  var K = P.knowledge || { nodes: [], edges: [] };
  var KN = K.nodes.slice(0, 40), byId = {};
  KN.forEach(function (k) { byId[k.id] = k; });
  var KE = K.edges.filter(function (e) { return byId[e.a] && byId[e.b]; });
  var srcName = { videos: "vidéos", searches: "recherches", docs: "pages de doc", questions: "questions à un assistant",
                  commits: "commits", agent_prompts: "consignes à un agent" };
  $("km-sum").textContent = KN.length + " notions repérées dans ce que j'ai regardé, cherché, lu et demandé (appris) et dans mes commits et consignes aux agents (pratiqué). " +
    "Deux notions sont reliées quand elles reviennent ensemble. Le cœur plein d'un nœud montre la part pratiquée, l'anneau la part seulement apprise.";
  var GW = 1000, GH = 640;
  var maxV = Math.max.apply(null, KN.map(function (k) { return k.learn_share + k.practice_share; }).concat([0.0001]));
  var maxW = Math.max.apply(null, KE.map(function (e) { return e.weight; }).concat([1]));
  var nbrs = {};
  KN.forEach(function (k, i) {
    k.r = 5 + Math.sqrt((k.learn_share + k.practice_share) / maxV) * 17;
    var a = i * 2.39996, rad = 40 + 9 * Math.sqrt(i) * 4;   /* sunflower start: deterministic, no overlap */
    k.x = GW / 2 + Math.cos(a) * rad; k.y = GH / 2 + Math.sin(a) * rad; k.vx = 0; k.vy = 0;
    nbrs[k.id] = {}; nbrs[k.id][k.id] = 1;
  });
  KE.forEach(function (e) { nbrs[e.a][e.b] = 1; nbrs[e.b][e.a] = 1; });
  var simAlpha = 1, dragging = null;
  function simTick() {
    var i, j, a, b, dx, dy, d2, d, f;
    for (i = 0; i < KN.length; i++) {
      a = KN[i];
      for (j = i + 1; j < KN.length; j++) {
        b = KN[j]; dx = b.x - a.x; dy = b.y - a.y; d2 = dx * dx + dy * dy || 1;
        f = 9000 * simAlpha / d2; d = Math.sqrt(d2);
        a.vx -= dx / d * f; a.vy -= dy / d * f; b.vx += dx / d * f; b.vy += dy / d * f;
        var min = a.r + b.r + 6;
        if (d < min) { var p = (min - d) / d * 0.25; a.x -= dx * p; a.y -= dy * p; b.x += dx * p; b.y += dy * p; }
      }
    }
    KE.forEach(function (e) {
      var s = byId[e.a], t = byId[e.b], ddx = t.x - s.x, ddy = t.y - s.y, dd = Math.sqrt(ddx * ddx + ddy * ddy) || 1,
          want = 120 + s.r + t.r, k2 = (0.008 + 0.03 * e.weight / maxW) * simAlpha * (dd - want) / dd;
      s.vx += ddx * k2; s.vy += ddy * k2; t.vx -= ddx * k2; t.vy -= ddy * k2;
    });
    KN.forEach(function (k) {
      var lone = Object.keys(nbrs[k.id]).length < 3 ? 4 : 1;   /* few links: pulled in, so it does not drift off */
      k.vx += (GW / 2 - k.x) * 0.006 * lone * simAlpha;
      k.vy += (GH / 2 - k.y) * 0.009 * lone * simAlpha;
      if (k === dragging) { k.vx = k.vy = 0; return; }
      k.vx *= 0.6; k.vy *= 0.6;
      k.x += k.vx; k.y += k.vy;
    });
    simAlpha = Math.max(simAlpha * 0.985, dragging ? 0.3 : 0);
  }
  var mix = function (t) {   /* light teal (learned) -> light cobalt (practised), readable on the dark canvas */
    var A = [46, 196, 170], B = [110, 150, 255];
    return "rgb(" + A.map(function (v, i) { return Math.round(v + (B[i] - v) * t); }).join(",") + ")";
  };
  var host = $("km-svg");
  var ksvg = el("svg", { viewBox: "0 0 " + GW + " " + GH, role: "group", "aria-label": "Graphe des notions" }, host, true);
  var bg = el("rect", { class: "km-bg", x: -5000, y: -5000, width: 10000, height: 10000 }, ksvg, true);
  var world = el("g", {}, ksvg, true);
  var edgeLayer = el("g", {}, world, true), nodeLayer = el("g", {}, world, true);
  var edgeEls = KE.map(function (e) {
    return { e: e, el: el("line", { class: "km-edge", "stroke-width": 0.6 + e.weight / maxW * 2.4 }, edgeLayer, true) };
  });
  var nodeEls = {};
  KN.forEach(function (k, i) {
    var g = el("g", { class: "km-node", tabindex: "0", role: "button", "aria-pressed": "false",
                      "aria-label": k.label + " : appris " + n(k.learn) + ", pratiqué " + n(k.practice) }, nodeLayer, true);
    k.ring = el("circle", { class: "km-ring", r: k.r, stroke: mix(0) }, g, true);
    k.core = el("circle", { class: "km-core", r: Math.max(k.balance > 0 ? 2.5 : 0, k.r * Math.sqrt(k.balance)), fill: mix(k.balance) }, g, true);
    k.lbl = el("text", { class: "km-label" + (k.r > 11 || i < 14 ? " big" : ""), y: k.r + 14, "text-anchor": "middle", text: k.label }, g, true);
    k.g = g;
    g.addEventListener("pointerenter", function () { if (!dragging) hilite(k.id); });
    g.addEventListener("pointerleave", function () { if (!dragging) hilite(null); });
    g.addEventListener("focus", function () { hilite(k.id); });
    g.addEventListener("blur", function () { hilite(null); });
    g.addEventListener("keydown", function (ev) { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); select(k.id); } });
    g.addEventListener("pointerdown", function (ev) {
      ev.stopPropagation(); g.setPointerCapture(ev.pointerId);
      dragging = k; k.moved = false; simAlpha = Math.max(simAlpha, 0.3); wake();
    });
    g.addEventListener("pointermove", function (ev) {
      if (dragging !== k) return;
      var pt = toWorld(ev); k.x = pt.x; k.y = pt.y; k.moved = true;
    });
    g.addEventListener("pointerup", function () {
      if (dragging !== k) return;
      dragging = null; if (!k.moved) select(k.id);
    });
    nodeEls[k.id] = g;
  });
  /* view: zoom + pan */
  var view = { s: 1, x: 0, y: 0 };
  function applyView() {
    world.setAttribute("transform", "translate(" + view.x + "," + view.y + ") scale(" + view.s + ")");
    ksvg.classList.toggle("zoomed", view.s > 1.25);
  }
  function toWorld(ev) {
    var m = ksvg.getScreenCTM().inverse(), p = ksvg.createSVGPoint();
    p.x = ev.clientX; p.y = ev.clientY; p = p.matrixTransform(m);
    return { x: (p.x - view.x) / view.s, y: (p.y - view.y) / view.s };
  }
  function zoomAt(f, cx, cy) {
    var s = Math.max(0.5, Math.min(3, view.s * f));
    view.x = cx - (cx - view.x) * s / view.s; view.y = cy - (cy - view.y) * s / view.s; view.s = s; applyView();
  }
  ksvg.addEventListener("wheel", function (ev) {
    if (!ev.ctrlKey && !ev.metaKey) return;   /* plain wheel keeps scrolling the page */
    ev.preventDefault();
    var m = ksvg.getScreenCTM().inverse(), p = ksvg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY; p = p.matrixTransform(m);
    zoomAt(ev.deltaY < 0 ? 1.12 : 1 / 1.12, p.x, p.y);
  }, { passive: false });
  var pan = null;
  bg.addEventListener("pointerdown", function (ev) {
    bg.setPointerCapture(ev.pointerId); pan = { x: ev.clientX, y: ev.clientY, vx: view.x, vy: view.y, moved: false };
  });
  bg.addEventListener("pointermove", function (ev) {
    if (!pan) return;
    var sc = GW / ksvg.getBoundingClientRect().width;
    view.x = pan.vx + (ev.clientX - pan.x) * sc; view.y = pan.vy + (ev.clientY - pan.y) * sc;
    if (Math.abs(ev.clientX - pan.x) + Math.abs(ev.clientY - pan.y) > 3) pan.moved = true;
    applyView();
  });
  bg.addEventListener("pointerup", function () { pan = null; });
  var tools = el("div", { class: "km-tools" }, host);
  [["+", "Zoomer", function () { zoomAt(1.25, GW / 2, GH / 2); }],
   ["−", "Dézoomer", function () { zoomAt(1 / 1.25, GW / 2, GH / 2); }],
   ["Recentrer", "Recentrer la vue", function () { view = { s: 1, x: 0, y: 0 }; applyView(); }]].forEach(function (b) {
    var btn = el("button", { type: "button", "aria-label": b[1], text: b[0] }, tools);
    btn.addEventListener("click", b[2]);
  });
  function draw() {
    edgeEls.forEach(function (x) {
      var s = byId[x.e.a], t = byId[x.e.b];
      x.el.setAttribute("x1", s.x); x.el.setAttribute("y1", s.y); x.el.setAttribute("x2", t.x); x.el.setAttribute("y2", t.y);
    });
    KN.forEach(function (k) { k.g.setAttribute("transform", "translate(" + k.x.toFixed(1) + "," + k.y.toFixed(1) + ")"); });
  }
  var running = false, reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  function frame() {
    simTick(); draw();
    if (simAlpha > 0.002 || dragging) requestAnimationFrame(frame); else running = false;
  }
  function wake() { if (!running) { running = true; requestAnimationFrame(frame); } }
  if (reduce) { for (var it = 0; it < 500; it++) simTick(); simAlpha = 0; draw(); }
  else {
    for (var it2 = 0; it2 < 120; it2++) simTick();   /* start close to rest, let the last settling play */
    draw();
    new IntersectionObserver(function (es, ob) {
      if (es[0].isIntersecting) { wake(); ob.disconnect(); }
    }).observe(host);
  }
  /* highlight + detail */
  var selected = null;
  function hilite(id) {
    ksvg.classList.toggle("focus", !!id);
    edgeEls.forEach(function (x) { x.el.classList.toggle("on", !!id && (x.e.a === id || x.e.b === id)); });
    KN.forEach(function (k) {
      k.g.classList.toggle("near", !!id && !!nbrs[id][k.id]);
    });
  }
  function select(id) {
    selected = id;
    var k = byId[id];
    KN.forEach(function (o) { o.g.setAttribute("aria-pressed", String(o.id === id)); o.g.classList.toggle("sel", o.id === id); });
    var pn = $("km-panel");
    pn.innerHTML = "";
    el("h3", { text: k.label }, pn);
    el("p", { class: "grp", text: k.group }, pn);
    var sp = el("div", { class: "split", "aria-hidden": "true" }, pn);
    el("span", { style: "width:" + (100 - k.balance * 100) + "%" }, sp);
    el("span", { style: "width:" + (k.balance * 100) + "%" }, sp);
    el("p", { text: (k.balance < 0.35 ? "Surtout appris" : k.balance > 0.65 ? "Surtout pratiqué" : "Appris et pratiqué") +
                    " (" + Math.round(k.balance * 100) + " % de pratique)." }, pn);
    el("p", { class: "sub", text: "Appris : " + n(k.learn) }, pn);
    var dl1 = el("dl", {}, pn);
    ["videos", "searches", "docs", "questions"].forEach(function (s) { if (k.sources[s]) pair(dl1, srcName[s], n(k.sources[s])); });
    el("p", { class: "sub", text: "Pratiqué : " + n(k.practice) }, pn);
    var dl2 = el("dl", {}, pn);
    ["commits", "agent_prompts"].forEach(function (s) { if (k.sources[s]) pair(dl2, srcName[s], n(k.sources[s])); });
    var story = k.first_learned && k.first_practiced ?
      "Première trace d'apprentissage en " + mLabel(k.first_learned) + ", première pratique en " + mLabel(k.first_practiced) +
      (k.months_learn_to_practice > 0 ? ", " + plural(k.months_learn_to_practice, "mois", "mois") + " plus tard." :
       k.months_learn_to_practice < 0 ? " : pratiqué avant d'être étudié." : ", le même mois.") :
      k.first_learned ? "Appris depuis " + mLabel(k.first_learned) + ", pas encore pratiqué." : "Pratiqué depuis " + mLabel(k.first_practiced) + ".";
    el("p", { class: "story", text: story }, pn);
    var linked = Object.keys(nbrs[id]).filter(function (j) { return j !== id; }).map(function (j) { return byId[j].label; });
    if (linked.length) el("p", { text: "Reliée à : " + linked.join(", ") + "." }, pn);
    if (k.projects.length) el("p", { text: "Projets : " + k.projects.map(function (p) { return p.name + " (" + n(p.commits) + ")"; }).join(", ") + "." }, pn);
  }
  if (KN.length) select(KN[0].id);
  $("km-table").appendChild(table(["Notion", "Domaine", "Appris", "Pratiqué", "Équilibre", "Appris depuis", "Pratiqué depuis"],
    KN.map(function (k) { return [k.label, k.group, n(k.learn), n(k.practice), Math.round(k.balance * 100) + " % pratique",
                                  k.first_learned ? mLabel(k.first_learned) : "—", k.first_practiced ? mLabel(k.first_practiced) : "—"]; })));

  /* ------------------------------------------------------------------ rhythm heatmap */
  var R = (P.rhythm && P.rhythm.commits) || [];
  var days = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."];
  var flat = [].concat.apply([], R);
  var total = flat.reduce(function (a, b) { return a + b; }, 0) || 1;
  var hmax = Math.max.apply(null, flat.concat([1]));
  /* square-root scale: one very busy hour must not flatten every other cell */
  var q = [0.15, 0.35, 0.6, 0.85].map(function (f) { return Math.max(1, Math.round(hmax * f * f)); });
  var shades = ["#dfe5e8", "#b8c7ef", "#7f9be3", "#4a6fd9", "#1f4fd1", "#14202b"];
  var shadeOf = function (v) { if (!v) return shades[0]; for (var i = 0; i < q.length; i++) if (v <= q[i]) return shades[i + 1]; return shades[5]; };
  var CW = 40, CH = 26, HL = 44, HT = 22;
  var hs = el("svg", { viewBox: "0 0 " + (HL + 24 * CW) + " " + (HT + 7 * CH), "aria-hidden": "true", focusable: "false" }, $("heat"), true);
  for (var h = 0; h < 24; h += 3) el("text", { x: HL + h * CW + 2, y: 14, text: h + " h" }, hs, true);
  R.forEach(function (row, d) {
    el("text", { x: 0, y: HT + d * CH + 17, text: days[d] }, hs, true);
    row.forEach(function (v, hr) {
      var c = el("rect", { x: HL + hr * CW + 1, y: HT + d * CH + 1, width: CW - 2, height: CH - 2, fill: shadeOf(v) }, hs, true);
      el("title", { text: days[d] + " " + hr + " h : " + plural(v, "commit", "commits") }, c, true);
    });
  });
  var lg = $("heat-legend");
  el("span", { text: "Commits par créneau :" }, lg);
  var bounds = [0].concat(q);
  shades.forEach(function (s, i) {
    el("i", { style: "background:" + s + ";border:1px solid #b9c3ca", "aria-hidden": "true" }, lg);
    el("span", { text: i === 0 ? "0" : i === shades.length - 1 ? "> " + n(q[3]) : n(bounds[i - 1] + 1) + "–" + n(bounds[i]) }, lg);
  });
  var night = 0, weekend = 0, byHour = new Array(24).fill(0);
  R.forEach(function (row, d) { row.forEach(function (v, hr) { byHour[hr] += v; if (hr >= 22 || hr < 6) night += v; if (d >= 5) weekend += v; }); });
  var peakHour = byHour.indexOf(Math.max.apply(null, byHour));
  $("rythme-sum").textContent = "Heure locale des commits. Le pic est à " + peakHour + " h ; " + Math.round(night / total * 100) +
    " % des commits partent entre 22 h et 6 h, " + Math.round(weekend / total * 100) + " % le week-end.";
  $("heat-table").appendChild(table(["Jour"].concat(Array.from({ length: 24 }, function (_, i) { return i + " h"; })),
    R.map(function (row, d) { return [days[d]].concat(row.map(n)); })));

  /* ------------------------------------------------------------------ projects as spans */
  var PR = P.projects || [];
  var pm = PR.reduce(function (acc, p) { Object.keys(p.months || {}).forEach(function (k) { acc.push(k); }); return acc; }, []).sort();
  var m0 = pm[0], m1 = pm[pm.length - 1];
  var span = m0 ? (mDate(m1).getUTCFullYear() - mDate(m0).getUTCFullYear()) * 12 + mDate(m1).getUTCMonth() - mDate(m0).getUTCMonth() + 1 : 1;
  var idx = function (iso) { var d = new Date(iso); return (d.getUTCFullYear() - mDate(m0).getUTCFullYear()) * 12 + d.getUTCMonth() - mDate(m0).getUTCMonth() + (d.getUTCDate() - 1) / 31; };
  $("projets-sum").textContent = PR.length + " projets avec au moins un commit de ma part, du plus actif au moins actif. Chaque barre va du premier au dernier commit ; ouvrez une ligne pour le détail.";
  var spans = $("spans");
  var ax = el("div", { class: "months-axis", "aria-hidden": "true" }, spans);
  el("span", { text: "Projet" }, ax);
  var ticks = el("div", { class: "ticks", style: "grid-template-columns:repeat(" + span + ",1fr)" }, ax);
  for (var i = 0; i < span; i++) {
    var d = new Date(Date.UTC(mDate(m0).getUTCFullYear(), mDate(m0).getUTCMonth() + i, 1));
    el("span", { text: span > 10 && i % 2 ? "" : monthShort.format(d) }, ticks);
  }
  el("span", { text: "Commits", style: "text-align:right" }, ax);
  var SHOWN = 12;
  var spanBars = [];
  PR.forEach(function (p, k) {
    var row = el("div", { class: "span-row" }, spans);
    if (k >= SHOWN) row.hidden = true;
    var id = "pd-" + k;
    var btn = el("button", { class: "span-btn", type: "button", "aria-expanded": "false", "aria-controls": id }, row);
    el("span", { class: "span-name", text: p.name }, btn);
    var track = el("span", { class: "span-track", style: "--months:" + span, "aria-hidden": "true" }, btn);
    var a = idx(p.first), b = idx(p.last);
    var bar = el("span", { class: "span-bar", style: "left:" + (a / span * 100) + "%;width:" + (Math.max(b - a, 0.08) / span * 100) + "%" }, track);
    spanBars.push(bar);
    var cnt = el("span", { class: "span-count", text: n(p.commits) }, btn);
    if (p.languages && p.languages[0]) el("small", { text: p.languages[0].name }, cnt);
    var det = el("div", { class: "span-detail", id: id, hidden: "" }, row);
    var dl = el("dl", {}, det);
    [["Période", dayFmt.format(new Date(p.first)) + " au " + dayFmt.format(new Date(p.last))],
     ["Jours actifs", n(p.active_days)],
     ["Lignes", "+" + n(p.lines_added) + " / −" + n(p.lines_deleted)],
     ["Langages", (p.languages || []).map(function (l) { return l.name + " " + Math.round(l.share * 100) + " %"; }).join(", ") || "—"],
     ["Dépôts", n(p.repositories)],
     ["Co-écrits avec un agent", Math.round((p.ai_coauthored_share || 0) * 100) + " % des commits"]
    ].forEach(function (kv) { pair(dl, kv[0], kv[1]); });
    btn.addEventListener("click", function () {
      var open = btn.getAttribute("aria-expanded") === "true";
      btn.setAttribute("aria-expanded", String(!open));
      det.hidden = open;
      if (!open && window.gsap && motionOK()) gsap.from(det, { height: 0, opacity: 0, duration: 0.32, ease: "power2.out", clearProps: "height,opacity" });
    });
  });
  var more = $("more");
  if (PR.length > SHOWN) {
    more.hidden = false;
    more.textContent = "Afficher les " + (PR.length - SHOWN) + " autres projets";
    more.addEventListener("click", function () {
      var rows = spans.querySelectorAll(".span-row");
      for (var r = SHOWN; r < rows.length; r++) rows[r].hidden = false;
      more.hidden = true;
      var first = rows[SHOWN] && rows[SHOWN].querySelector("button");
      if (first) first.focus();
    });
  }

  /* ------------------------------------------------------------------ tools */
  var LCOL = ["#1f4fd1", "#8e3aa7", "#0f7b6c", "#14202b", "#f2c230", "#7f9be3", "#c79bd6", "#77b8ad", "#8a96a1", "#dfe5e8"];
  var L = P.languages || [];
  var lb = $("langbar");
  lb.setAttribute("aria-label", "Répartition des langages : " + L.map(function (l) { return l.name + " " + Math.round(l.share * 100) + " %"; }).join(", "));
  L.slice(0, 10).forEach(function (l, i) { el("span", { style: "width:" + (l.share * 100) + "%;background:" + LCOL[i] }, lb); });
  L.slice(0, 10).forEach(function (l, i) {
    var li = el("li", {}, $("langlist"));
    el("i", { style: "background:" + LCOL[i], "aria-hidden": "true" }, li);
    li.appendChild(document.createTextNode(l.name + " " + (l.share >= 0.01 ? Math.round(l.share * 100) + " %" : "< 1 %")));
  });
  var models = Object.keys((P.agents || {}).models || {}).filter(function (m) { return m.charAt(0) !== "<"; }).slice(0, 3);
  [[n(T.claude_sessions), "sessions Claude Code (" + n(T.claude_prompts) + " prompts)"],
   [n(T.codex_sessions), "sessions Codex (" + n(T.codex_prompts) + " prompts)"],
   [n(T.agent_tool_calls), "actions exécutées par les agents"],
   [n(T.gemini_prompts + (T.chatgpt_prompts || 0)), "questions à des assistants web"],
   [Math.round((T.ai_coauthored_commits || 0) / (T.commits || 1) * 100) + " %", "des commits co-signés par un agent"]
  ].forEach(function (f) { el("dt", { text: f[0] }, $("agents")); el("dd", { text: f[1] }, $("agents")); });
  if (models.length) el("p", { class: "models", text: "Modèles les plus utilisés : " + models.join(", ") + "." }, $("agents").parentNode);
  ((P.learning || {}).doc_domains || []).slice(0, 10).forEach(function (d) {
    var li = el("li", {}, $("domains")); el("span", { text: d.name }, li); el("span", { text: plural(d.visits, "visite", "visites") }, li);
  });
  ((P.learning || {}).channels || []).slice(0, 10).forEach(function (c) {
    var li = el("li", {}, $("channels")); el("span", { text: c.name }, li); el("span", { text: plural(c.videos, "vidéo", "vidéos") }, li);
  });

  /* ------------------------------------------------------------------ open source */
  var OS = P.open_source || [];
  $("os-sum").textContent = OS.length ? plural(OS.length, "pull request fusionnée", "pull requests fusionnées") + " dans des projets tiers, d'après l'export de l'API GitHub." :
    "Aucun export GitHub importé pour l'instant.";
  OS.slice().reverse().forEach(function (p) {
    var li = el("li", {}, $("prs"));
    el("span", { class: "pr-date", text: p.merged_at ? dayFmt.format(new Date(p.merged_at)) : "—" }, li);
    var t = el("span", { class: "pr-title", text: p.title || "PR #" + p.number }, li);
    el("span", { class: "pr-repo", text: (p.repo || "") + " #" + p.number }, t);
    var s = el("span", { class: "pr-size" }, li);
    el("span", { class: "add", text: "+" + n(p.additions) }, s);
    s.appendChild(document.createTextNode(" "));
    el("span", { class: "del", text: "−" + n(p.deletions) }, s);
  });

  /* ------------------------------------------------------------------ method */
  var D = P.definitions || {};
  var dn = { commits: "Commits", agent_prompts: "Prompts d'agents", chat_prompts: "Prompts web", videos_technical: "Vidéos techniques",
             docs_visits: "Pages de doc", rhythm: "Rythme", ai_coauthored: "Co-signés par un agent", languages: "Langages", lines: "Lignes" };
  var FR = {
    commits: "Commits distincts signés par une de mes identités confirmées ; dépôts tiers et vendorisés exclus.",
    agent_prompts: "Consignes tapées dans Claude Code et Codex, comptées le mois où la session commence.",
    chat_prompts: "Questions envoyées à des assistants web (Gemini, ChatGPT), d'après les exports de compte.",
    videos_technical: "Vidéos YouTube classées techniques par mots-clés et liste de chaînes : une estimation.",
    docs_visits: "Visites de pages de documentation technique dans le navigateur.",
    rhythm: "Commits par jour de la semaine et heure locale de l'auteur.",
    ai_coauthored: "Le message de commit porte une mention Co-Authored-By d'un assistant IA.",
    languages: "Lignes ajoutées et supprimées dans mes commits, par extension. Fichiers générés, verrous et changements de plus de 5 000 lignes sur un fichier exclus.",
    lines: "Même filtre que les langages : fichiers de code seulement."
  };
  Object.keys(D).forEach(function (k) { pair($("defs"), dn[k] || k, FR[k] || D[k]); });
  $("stamp").textContent = "Données générées le " + dayFmt.format(new Date(P.generated_at)) + " à partir de " + plural((P.sources || []).length, "source", "sources") + ".";

  /* ------------------------------------------------------------------ reading progress (no animation needed) */
  var ph = document.querySelector(".playhead span");
  function progress() {
    var max = document.documentElement.scrollHeight - innerHeight;
    ph.style.transform = "scaleX(" + (max > 0 ? scrollY / max : 0) + ")";
  }
  addEventListener("scroll", progress, { passive: true });
  addEventListener("resize", progress);
  progress();

  /* ------------------------------------------------------------------ motion: one load sequence + project reveal */
  function motionOK() { return !matchMedia("(prefers-reduced-motion: reduce)").matches; }
  setCursor(peak);
  if (!window.gsap) return;
  if (window.ScrollTrigger) gsap.registerPlugin(ScrollTrigger);
  var mm = gsap.matchMedia();
  mm.add("(prefers-reduced-motion: no-preference)", function () {
    var tl = gsap.timeline({ defaults: { ease: "power3.out" } });
    tl.from("#name", { y: 24, opacity: 0, duration: 0.7 })
      .from("#lede", { y: 12, opacity: 0, duration: 0.5 }, "-=0.4")
      .from(bars, { scaleY: 0, transformOrigin: "50% 100%", duration: 0.5, ease: "power2.out",
                    stagger: { each: 0.012, from: "start" } }, "-=0.2")
      .from(cursor, { opacity: 0, duration: 0.3 });
    if (window.ScrollTrigger) {
      gsap.from(spanBars.filter(function (b) { return !b.closest(".span-row").hidden; }), {
        scaleX: 0, duration: 0.6, ease: "power2.out", stagger: 0.05,
        scrollTrigger: { trigger: "#spans", start: "top 80%", once: true }
      });
    }
  });
})();
