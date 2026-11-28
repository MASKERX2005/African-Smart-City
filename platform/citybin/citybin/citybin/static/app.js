/* CityBin Copilot front end. No framework, no inline code (strict CSP), text is always set with
   textContent so nothing from the server can inject markup. */
(function () {
  "use strict";
  var body = document.body, PAGE = body.dataset.page;
  var CSRF = (document.querySelector('meta[name="csrf"]') || {}).content || "";
  var STATUS = { ok: "Fine", warn: "Empty soon", urgent: "Urgent", offline: "Not reporting" };
  var STATE_LABEL = { detected: "Detected", notified: "Company notified", on_the_way: "On the way", emptied: "Emptied" };

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "class") n.className = attrs[k];
      else if (k === "text") n.textContent = attrs[k];
      else if (k === "on") Object.keys(attrs.on).forEach(function (e) { n.addEventListener(e, attrs.on[e]); });
      else if (k === "style") Object.keys(attrs.style).forEach(function (s) { n.style[s] = attrs.style[s]; });
      else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c != null) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }
  function $(id) { return document.getElementById(id); }
  function clear(n) { while (n && n.firstChild) n.removeChild(n.firstChild); return n; }
  function toast(msg) {
    var t = el("div", { class: "toast", role: "status", text: msg }); document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, 3500);
  }
  function api(method, url, data) {
    var opt = { method: method, headers: { "X-CSRF-Token": CSRF }, credentials: "same-origin" };
    if (data !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(data); }
    return fetch(url, opt).then(function (r) {
      if (r.status === 401) { location.href = "/login"; throw new Error("login"); }
      return r.json().then(function (j) { j._status = r.status; return j; });
    });
  }
  function ago(ts) {
    if (!ts) return "never";
    var s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (s < 60) return s + " seconds ago";
    if (s < 3600) return Math.floor(s / 60) + " minutes ago";
    if (s < 86400) return Math.floor(s / 3600) + " hours ago";
    return Math.floor(s / 86400) + " days ago";
  }
  function clock(ts) { return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
  function badge(status) { return el("span", { class: "badge " + status, text: STATUS[status] || status }); }
  function bar(pct, color) {
    var i = el("i"); i.style.width = Math.max(0, pct) + "%"; i.style.background = color;
    return el("div", { class: "bar" }, [i]);
  }
  function statusColor(s) { return { ok: "var(--ok)", warn: "var(--warn)", urgent: "var(--urgent)", offline: "var(--off)" }[s]; }
  function compText(b) {
    return b.comps.map(function (c, i) { return c.label + " " + (b.fills[i] >= 0 ? b.fills[i] + "%" : "fault"); }).join(", ");
  }
  function poll(fn, ms) { fn(); setInterval(fn, ms || 4000); }

  // ---------------------------------------------------------------- actions shared by pages
  function act(alertId, state, truck) {
    return api("POST", "/api/alerts/" + alertId + "/state", { state: state, truck_id: truck || null })
      .then(function (r) { toast(r.message || (r.ok ? "Done" : "Not allowed")); return r; });
  }
  function planActions(p, after) {
    return el("div", { class: "plan" }, [
      el("b", { text: "Plan " + p.id }), el("span", { text: p.summary }),
      el("div", { class: "chips" }, [
        el("button", { class: "btn pri sm", text: "Approve and notify", on: { click: function () {
          api("POST", "/api/plans/" + p.id + "/approve").then(function (r) { toast(r.message); after(); }); } } }),
        el("button", { class: "btn sm", text: "Reject", on: { click: function () {
          api("POST", "/api/plans/" + p.id + "/reject").then(function (r) { toast(r.message); after(); }); } } })])]);
  }

  // ---------------------------------------------------------------- command center
  var pages = {};
  pages.command = function () {
    var last = null, popup = null;
    function kpi(label, value, cls) { return el("div", { class: "kpi " + (cls || "") }, [el("span", { text: label }), el("b", { text: String(value) })]); }
    function render(s) {
      last = s;
      $("updated").textContent = s.bins.length + " bins, updated " + clock(s.now);
      var k = clear($("kpis"));
      k.append(kpi("Urgent now", s.counts.urgent, s.counts.urgent ? "urgent" : ""), kpi("To empty soon", s.counts.warn, s.counts.warn ? "warn" : ""),
        kpi("Waiting for a company", s.waiting_company), kpi("Emptied in 24 h", s.emptied_24h));
      drawMap(s); drawQueue(s); drawSuggest(s);
    }
    function drawMap(s) {
      var m = $("map"), q = ($("q").value || "").toLowerCase();
      Array.prototype.slice.call(m.querySelectorAll(".pin")).forEach(function (p) { p.remove(); });
      s.bins.forEach(function (b) {
        var hit = !q || (b.id + " " + b.place).toLowerCase().indexOf(q) >= 0;
        var p = el("button", { class: "pin " + b.status, type: "button", "aria-label": b.id + " " + b.place + ", " + STATUS[b.status], text: b.worst >= 0 ? String(b.worst) : "?" });
        p.style.left = b.x + "%"; p.style.top = b.y + "%"; p.style.opacity = hit ? "1" : ".25";
        p.addEventListener("click", function () { showPop(b, p); });
        m.appendChild(p);
      });
    }
    function showPop(b, p) {
      if (popup) popup.remove();
      popup = el("div", { class: "pop" }, [el("h3", { text: b.id + " " + b.place }), el("p", { text: STATUS[b.status] + ". " + compText(b) }),
        el("a", { class: "btn pri sm", href: "/bins/" + encodeURIComponent(b.id), text: "Open bin" })]);
      popup.style.left = p.style.left; popup.style.top = p.style.top;
      $("map").appendChild(popup);
    }
    function drawQueue(s) {
      var q = clear($("queue"));
      if (!s.alerts.length) { q.appendChild(el("p", { class: "empty", text: "Nothing to collect. All bins are below the warning level." })); return; }
      s.alerts.slice(0, 8).forEach(function (a) {
        q.appendChild(el("div", { class: "row" }, [
          el("div", { class: "grow" }, [el("b", { text: a.bin + " " + a.place }), el("small", { text: a.comp_label + " " + a.fill + "%, " + (a.company || "no company") + ", " + STATE_LABEL[a.state] })]),
          el("span", { class: "badge " + a.level, text: a.level === "urgent" ? "Urgent" : "Soon" }),
          el("a", { class: "btn sm", href: "/dispatch", text: "Open" })]));
      });
    }
    function drawSuggest(s) {
      var c = clear($("suggest"));
      c.appendChild(el("h2", { text: "Copilot suggestion" }));
      if (s.plans.length) { s.plans.slice(0, 2).forEach(function (p) { c.appendChild(planActions(p, load)); }); return; }
      c.appendChild(el("p", { class: "empty", text: "No plan waiting. Ask the copilot to look at the whole city and propose pickups." }));
      c.appendChild(el("button", { class: "btn pri", text: "Propose a pickup plan", on: { click: function () {
        api("POST", "/api/copilot/ask", { text: "plan a pickup" }).then(function (r) { toast(r.reply); load(); }); } } }));
    }
    function load() { api("GET", "/api/state").then(render); }
    $("q").addEventListener("input", function () { if (last) drawMap(last); });
    poll(load);
  };

  // ---------------------------------------------------------------- bins list
  pages.bins = function () {
    var last = null, zoneSet = false;
    function render() {
      if (!last) return;
      var q = ($("q").value || "").toLowerCase(), z = $("zone").value;
      if (!zoneSet) {
        var zs = {}; last.bins.forEach(function (b) { zs[b.zone] = 1; });
        Object.keys(zs).sort().forEach(function (v) { $("zone").appendChild(el("option", { value: v, text: v })); }); zoneSet = true;
      }
      $("updated").textContent = "Updated " + clock(last.now);
      var l = clear($("list"));
      last.bins.filter(function (b) { return (!z || b.zone === z) && (!q || (b.id + " " + b.place).toLowerCase().indexOf(q) >= 0); })
        .forEach(function (b) {
          l.appendChild(el("a", { class: "row", href: "/bins/" + encodeURIComponent(b.id) }, [
            el("div", { class: "grow" }, [el("b", { text: b.id + "  " + b.place }), el("small", { text: b.zone + ". " + compText(b) })]),
            el("div", { style: { width: "120px" } }, [bar(b.worst, statusColor(b.status))]), badge(b.status)]));
        });
    }
    $("q").addEventListener("input", render); $("zone").addEventListener("change", render);
    poll(function () { api("GET", "/api/state").then(function (s) { last = s; render(); }); });
  };

  // ---------------------------------------------------------------- one bin
  function lineChart(history, comps) {
    var ns = "http://www.w3.org/2000/svg", W = 640, H = 150, svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("class", "spark"); svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Fill level of each compartment over the last 24 hours");
    function line(x1, y1, x2, y2, stroke, w, dash) {
      var l = document.createElementNS(ns, "line");
      [["x1", x1], ["y1", y1], ["x2", x2], ["y2", y2], ["stroke", stroke], ["stroke-width", w]].forEach(function (a) { l.setAttribute(a[0], a[1]); });
      if (dash) l.setAttribute("stroke-dasharray", dash); svg.appendChild(l);
    }
    [0, 50, 100].forEach(function (v) { line(0, H - v * 1.4 - 5, W, H - v * 1.4 - 5, "#9DB0A6", 0.5); });
    line(0, H - 95 * 1.4 - 5, W, H - 95 * 1.4 - 5, "#C93C2E", 1, "4 4");
    if (history.length < 2) { return svg; }
    var t0 = history[0].ts, t1 = history[history.length - 1].ts || t0 + 1;
    comps.forEach(function (c, i) {
      var pts = history.filter(function (h) { return h.fills[i] >= 0; }).map(function (h) {
        return ((h.ts - t0) / Math.max(1, t1 - t0) * W).toFixed(1) + "," + (H - h.fills[i] * 1.4 - 5).toFixed(1); });
      var p = document.createElementNS(ns, "polyline"); p.setAttribute("points", pts.join(" ")); p.setAttribute("fill", "none");
      p.setAttribute("stroke", c.color); p.setAttribute("stroke-width", "2.5"); p.setAttribute("stroke-linejoin", "round"); svg.appendChild(p);
    });
    return svg;
  }
  pages.bin = function () {
    var id = body.dataset.bin;
    function load() {
      api("GET", "/api/bins/" + encodeURIComponent(id)).then(function (r) {
        if (r.error) { $("title").textContent = "Bin not found"; return; }
        var b = r.bin;
        $("title").textContent = b.id + "  " + b.place; $("sub").textContent = "Zone " + b.zone;
        clear($("status")).appendChild(badge(b.status));
        var t = clear($("tubes"));
        b.comps.forEach(function (c, i) {
          var v = b.fills[i], fill = el("i"); fill.style.height = Math.max(0, v) + "%"; fill.style.background = c.color;
          t.appendChild(el("div", { class: "tb" }, [el("b", { text: v >= 0 ? v + "%" : "fault" }), el("div", { class: "tube" }, [fill]), el("span", { text: c.label })]));
        });
        $("eta").textContent = b.eta_text;
        var ch = clear($("chart")); ch.appendChild(lineChart(r.history, b.comps));
        ch.appendChild(el("div", { class: "chips" }, b.comps.map(function (c) { return el("span", { class: "badge", text: c.label }); })));
        ch.appendChild(el("small", { class: "empty", text: "Dashed red line: urgent level." }));
        var d = clear($("device"));
        [["Device", b.device_id || "none"], ["Last message", ago(b.last_seen)], ["Signal", b.rssi != null ? b.rssi + " dBm" : "unknown"],
         ["Firmware", b.fw || "unknown"], ["Lid", b.locked ? "Locked (full)" : "Open"]].forEach(function (kv) {
          d.appendChild(el("div", { class: "row" }, [el("div", { class: "grow", text: kv[0] }), el("b", { text: kv[1] })])); });
        var a = clear($("alert"));
        if (!r.alert) a.appendChild(el("p", { class: "empty", text: "No open alert." }));
        else {
          a.append(el("div", { class: "row" }, [el("div", { class: "grow" }, [el("b", { text: STATE_LABEL[r.alert.state] }), el("small", { text: r.alert.comp_label + " " + r.alert.fill + "%, " + (r.alert.company || "no company") })]),
            el("span", { class: "badge " + r.alert.level, text: r.alert.level })]),
            el("a", { class: "btn sm", href: "/dispatch", text: "Go to dispatch" }));
        }
        var e = clear($("events"));
        if (!r.events.length) e.appendChild(el("p", { class: "empty", text: "Nothing yet." }));
        r.events.forEach(function (ev) { e.appendChild(el("div", { class: "row" }, [el("div", { class: "grow" }, [el("b", { text: ev.action.replace(/_/g, " ") }), el("small", { text: ev.detail })]), el("small", { text: clock(ev.ts) })])); });
      });
    }
    poll(load);
  };

  // ---------------------------------------------------------------- dispatch
  pages.dispatch = function () {
    var COLS = [["detected", "Detected"], ["notified", "Company notified"], ["on_the_way", "On the way"], ["emptied", "Emptied"]];
    function card(a, trucks) {
      var actions = [];
      if (a.state === "detected") actions.push(el("button", { class: "btn pri sm", text: "Notify company", on: { click: function () { act(a.id, "notified").then(load); } } }));
      if (a.state === "notified" || a.state === "detected") {
        var sel = el("select", { "aria-label": "Truck for " + a.bin }, trucks.filter(function (t) { return !a.company || t.company === a.company; }).map(function (t) { return el("option", { value: t.id, text: t.name + " (" + t.company + ")" }); }));
        actions.push(sel, el("button", { class: "btn sm", text: "On the way", on: { click: function () { act(a.id, "on_the_way", sel.value).then(load); } } }));
      }
      if (a.state === "on_the_way" || a.state === "notified" || a.state === "detected")
        actions.push(el("button", { class: "btn sm", text: "Mark emptied", on: { click: function () { act(a.id, "emptied").then(load); } } }));
      return el("div", { class: "tk " + (a.state === "emptied" ? "" : a.level) }, [
        el("b", { text: a.bin + "  " + a.place }), el("small", { text: a.comp_label + " " + a.fill + "%" + (a.predicted ? " (forecast)" : "") }),
        el("small", { text: (a.company || "no company") + (a.truck ? ", " + a.truck : "") + (a.escalated ? ", escalated" : "") }),
        a.state === "emptied" ? null : el("div", { class: "chips" }, actions)]);
    }
    function load() {
      api("GET", "/api/alerts").then(function (r) {
        var b = clear($("board"));
        COLS.forEach(function (c) {
          var items = r.alerts.filter(function (a) { return a.state === c[0]; });
          var col = el("div", { class: "colm" }, [el("h3", {}, [el("span", { text: c[1] }), el("span", { text: String(items.length) })])]);
          if (!items.length) col.appendChild(el("p", { class: "empty", text: "None" }));
          items.forEach(function (a) { col.appendChild(card(a, r.trucks)); });
          b.appendChild(col);
        });
      });
      api("GET", "/api/state").then(function (s) {
        var R = s.rules, ru = clear($("rules"));
        [["Warning level", R.WARN_PCT + "%: tell the company by email"], ["Urgent level", R.URGENT_PCT + "%: SMS too, lid locks"],
         ["No answer after", Math.round(R.ESCALATE_AFTER_S / 60) + " minutes: repeat and copy the supervisor"], ["Counts as emptied", "below " + R.EMPTIED_BELOW_PCT + "%"],
         ["Bin silent after", R.OFFLINE_AFTER_S + " seconds"]].forEach(function (kv) {
          ru.appendChild(el("div", { class: "row" }, [el("div", { class: "grow", text: kv[0] }), el("b", { text: kv[1] })])); });
      });
      api("GET", "/api/outbox").then(function (r) {
        var o = clear($("outbox"));
        if (!r.items.length) o.appendChild(el("p", { class: "empty", text: "No message sent yet." }));
        r.items.slice(0, 6).forEach(function (m) {
          o.appendChild(el("div", { class: "row" }, [el("span", { class: "badge", text: m.channel }),
            el("div", { class: "grow" }, [el("b", { text: m.subject }), el("small", { text: "To " + m.to_addr + ", " + clock(m.ts) + ", " + m.status })])]));
        });
      });
    }
    poll(load, 5000);
  };

  // ---------------------------------------------------------------- copilot
  pages.copilot = function () {
    var chat = $("chat");
    function say(text, me) { chat.appendChild(el("div", { class: "msg " + (me ? "me" : "bot"), text: text })); chat.scrollTop = chat.scrollHeight; return chat.lastChild; }
    function plans() {
      api("GET", "/api/state").then(function (s) {
        var p = clear($("plans"));
        if (!s.plans.length) p.appendChild(el("p", { class: "empty", text: "No plan waiting." }));
        s.plans.forEach(function (x) { p.appendChild(planActions(x, plans)); });
      });
    }
    function ask(text) {
      if (!text.trim()) return;
      say(text, true);
      api("POST", "/api/copilot/ask", { text: text }).then(function (r) { say(r.reply || "Something went wrong."); plans(); });
    }
    say("Hello. I watch every bin in the city. Ask me what is full, what is filling fast, or tell me to plan a pickup.");
    ["Which bins are full?", "What is filling fast?", "Plan a pickup", "Which bins are offline?"].forEach(function (t) {
      $("chips").appendChild(el("button", { class: "chip", type: "button", text: t, on: { click: function () { ask(t); } } })); });
    $("form").addEventListener("submit", function (e) { e.preventDefault(); var v = $("text").value; $("text").value = ""; ask(v); });
    plans(); setInterval(plans, 6000);
  };

  // ---------------------------------------------------------------- devices (admin)
  pages.devices = function () {
    function load() {
      api("GET", "/api/devices").then(function (r) {
        var c = clear($("chain"));
        c.append(el("span", { class: "dot" + (r.chain.ok ? "" : " bad") }), el("span", { text: r.chain.ok ? "Audit chain intact (" + r.chain.entries + " entries)" : "CHAIN BROKEN at entry " + r.chain.broken_at }));
        var d = clear($("devs")), tb = el("table", {}, [el("thead", {}, [el("tr", {}, ["Device", "Type", "Bins", "Key fingerprint", "Last message", ""].map(function (h) { return el("th", { text: h }); }))])]);
        var tbody = el("tbody");
        r.devices.forEach(function (x) {
          tbody.appendChild(el("tr", {}, [el("td", {}, [el("b", { text: x.id }), el("br"), el("small", { text: x.hw })]), el("td", { text: x.role }), el("td", { text: String(x.bins) }),
            el("td", { class: "mono", text: x.fingerprint }),
            el("td", {}, [x.revoked ? el("span", { class: "badge urgent", text: "Revoked" }) : el("span", { class: "badge " + (x.online ? "ok" : "offline"), text: x.online ? "Online" : "Silent" }), el("br"), el("small", { text: ago(x.last_seen) })]),
            el("td", {}, [x.revoked ? null : el("button", { class: "btn danger sm", text: "Revoke key", on: { click: function () {
              if (confirm("Revoke the key of " + x.id + "? It will be refused immediately.")) api("POST", "/api/devices/" + encodeURIComponent(x.id) + "/revoke").then(function () { toast("Key revoked"); load(); }); } } })])]));
        });
        tb.appendChild(tbody); d.appendChild(tb);
        var k = clear($("counters"));
        [["Verified", "messages_verified"], ["Readings accepted", "readings_accepted"], ["Refused", "messages_refused"], ["Alerts opened", "alerts_opened"]].forEach(function (kv) {
          k.appendChild(el("div", { class: "row" }, [el("div", { class: "grow", text: kv[0] }), el("b", { text: String(r.counters[kv[1]] || 0) })])); });
        var f = clear($("refused"));
        if (!r.refused.length) f.appendChild(el("p", { class: "empty", text: "Nothing refused." }));
        r.refused.forEach(function (x) { f.appendChild(el("div", { class: "row" }, [el("div", { class: "grow" }, [el("b", { text: x.actor }), el("small", { text: x.detail })]), el("small", { text: clock(x.ts) })])); });
        var a = clear($("audit")), t2 = el("table", {}, [el("thead", {}, [el("tr", {}, ["#", "Time", "Who", "What", "Result", "Fingerprint"].map(function (h) { return el("th", { text: h }); }))])]), tb2 = el("tbody");
        r.audit.forEach(function (x) { tb2.appendChild(el("tr", {}, [el("td", { text: String(x.id) }), el("td", { text: clock(x.ts) }), el("td", { text: x.actor }), el("td", { text: x.action.replace(/_/g, " ") + (x.target ? " " + x.target : "") + (x.detail ? ": " + x.detail : "") }), el("td", { text: x.result }), el("td", { class: "mono", text: x.hash.slice(0, 10) })])); });
        t2.appendChild(tb2); a.appendChild(t2);
      });
    }
    poll(load, 6000);
  };

  // ---------------------------------------------------------------- collector (phone)
  pages.collector = function () {
    function load() {
      api("GET", "/api/collector").then(function (r) {
        $("sub").textContent = (r.truck ? "Truck " + r.truck + ". " : "") + r.alerts.length + " to empty";
        var j = clear($("jobs"));
        if (!r.alerts.length) j.appendChild(el("p", { class: "empty", text: "No pickups waiting. Well done." }));
        r.alerts.forEach(function (a) {
          var btns = [];
          if (a.state === "notified") btns.push(el("button", { class: "btn pri", text: "I am on the way", on: { click: function () { act(a.id, "on_the_way").then(load); } } }));
          btns.push(el("button", { class: "btn" + (a.state === "on_the_way" ? " pri" : ""), text: "Emptied", on: { click: function () { act(a.id, "emptied").then(load); } } }));
          j.appendChild(el("div", { class: "job " + a.level }, [el("span", { class: "badge " + a.level, text: a.level === "urgent" ? "Urgent" : "Empty soon" }),
            el("div", { class: "big", text: a.bin + "  " + a.place }), el("span", { text: a.comp_label + " " + a.fill + "% full. Zone " + a.zone + "." }), el("div", { class: "chips" }, btns)]));
        });
      });
    }
    poll(load, 5000);
  };

  if (pages[PAGE]) pages[PAGE]();
})();
