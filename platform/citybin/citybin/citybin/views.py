"""Web pages and JSON API for people (operators, admins, collectors)."""
import hmac

from flask import Blueprint, Response, current_app, g, jsonify, redirect, render_template, request, session, url_for

from . import alerts, audit, copilot, fleet
from .db import counters, get_db, now
from .security import csrf_token, current_user, login_required, try_login

web = Blueprint("web", __name__)
api = Blueprint("api", __name__)
STAFF = ("admin", "operator")


# ----------------------------------------------------------------------------- helpers
def _alert_dict(db, a):
    b = db.execute("SELECT * FROM bins WHERE id=?", (a["bin_id"],)).fetchone()
    names = fleet.comp_names(b)
    comp = names[a["comp"]] if a["comp"] < len(names) else "general"
    co = db.execute("SELECT name FROM companies WHERE id=?", (a["company_id"],)).fetchone() if a["company_id"] else None
    return {"id": a["id"], "bin": a["bin_id"], "place": b["place"], "zone": b["zone"], "comp": comp,
            "comp_label": fleet.comp_label(comp), "level": a["level"], "state": a["state"], "fill": a["fill"],
            "opened_at": a["opened_at"], "notified_at": a["notified_at"], "closed_at": a["closed_at"],
            "company": co["name"] if co else None, "truck": a["truck_id"], "escalated": bool(a["escalated"]),
            "predicted": bool(a["predicted"])}


def _bin_dict(db, cfg, b, t, with_forecast=True):
    fills = fleet.parse_fills(b["last_fill"])
    names = fleet.comp_names(b)
    fc = fleet.forecast(db, b, cfg, t) if with_forecast else {"best_eta_h": None, "rates": []}
    idx, w = fleet.worst(fills)
    return {"id": b["id"], "place": b["place"], "zone": b["zone"], "x": b["map_x"], "y": b["map_y"],
            "status": fleet.status_of(b, cfg, t), "fills": fills, "worst": w,
            "comps": [{"name": n, "label": fleet.comp_label(n), "color": fleet.STREAM_COLORS.get(n, "#7B8681")}
                      for n in names],
            "eta_h": fc["best_eta_h"], "eta_text": fleet.eta_text(fc["best_eta_h"]), "rates": fc["rates"],
            "last_seen": b["last_seen"], "locked": bool(b["locked"]), "rssi": b["rssi"], "fw": b["fw"],
            "device_id": b["device_id"]}


def _company_of_user(db):
    u = g.user
    if u["role"] != "collector" or not u.get("truck_id"):
        return None
    t = db.execute("SELECT company_id FROM trucks WHERE id=?", (u["truck_id"],)).fetchone()
    return t["company_id"] if t else None


# ----------------------------------------------------------------------------- pages
@web.get("/")
def home():
    u = current_user()
    if not u:
        return redirect(url_for("web.login"))
    return redirect(url_for("web.collector" if u["role"] == "collector" else "web.command"))


@web.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not (sent and hmac.compare_digest(sent.encode(), session.get("csrf", "").encode())):
            error = "Session expired. Try again."
        else:
            row, error = try_login(request.form.get("username", "")[:60], request.form.get("password", "")[:200])
            if row:
                session.clear()
                session.permanent = True
                session.update(user=row["username"], role=row["role"], truck_id=row["truck_id"])
                csrf_token()
                nxt = request.args.get("next", "")
                if not (nxt.startswith("/") and not nxt.startswith("//")):
                    nxt = ""
                return redirect(nxt or url_for("web.home"))
    return render_template("login.html", error=error, csrf=csrf_token())


@web.post("/logout")
@login_required()
def logout():
    audit.log(get_db(), g.user["username"], "logout")
    session.clear()
    return redirect(url_for("web.login"))


def _page(name, title, roles=STAFF, **extra):
    @login_required(*roles)
    def view(**kw):
        return render_template(f"{name}.html", title=title, user=g.user, csrf=csrf_token(), page=name, **extra, **kw)
    view.__name__ = name
    return view


web.add_url_rule("/command", "command", _page("command", "Command center"))
web.add_url_rule("/bins", "bins", _page("bins", "Bins"))
web.add_url_rule("/bins/<bin_id>", "bin", _page("bin", "Bin"))
web.add_url_rule("/dispatch", "dispatch", _page("dispatch", "Dispatch"))
web.add_url_rule("/copilot", "copilot", _page("copilot", "Copilot"))
web.add_url_rule("/devices", "devices", _page("devices", "Devices and audit", roles=("admin",)))
web.add_url_rule("/collector", "collector", _page("collector", "My pickups", roles=("collector", "admin", "operator")))


# ----------------------------------------------------------------------------- state
@api.get("/api/state")
@login_required(*STAFF)
def state():
    db, cfg, t = get_db(), current_app.config, now()
    bins = [_bin_dict(db, cfg, b, t) for b in db.execute("SELECT * FROM bins ORDER BY id")]
    open_alerts = [_alert_dict(db, a) for a in db.execute(
        "SELECT * FROM alerts WHERE state!='emptied' ORDER BY level='urgent' DESC, opened_at")]
    since = t - 86400
    emptied = db.execute("SELECT COUNT(*) c FROM alerts WHERE state='emptied' AND closed_at>=?", (since,)).fetchone()["c"]
    counts = {s: sum(1 for b in bins if b["status"] == s) for s in ("ok", "warn", "urgent", "offline")}
    pending = [dict(p) for p in db.execute("SELECT * FROM plans WHERE status='pending' ORDER BY id DESC LIMIT 5")]
    return jsonify(now=t, bins=bins, alerts=open_alerts, counts=counts, emptied_24h=emptied,
                   waiting_company=sum(1 for a in open_alerts if a["state"] in ("detected", "notified")),
                   on_the_way=sum(1 for a in open_alerts if a["state"] == "on_the_way"),
                   plans=pending, rules={k: cfg[k] for k in ("WARN_PCT", "URGENT_PCT", "EMPTIED_BELOW_PCT",
                                                             "ESCALATE_AFTER_S", "OFFLINE_AFTER_S")})


@api.get("/api/bins/<bin_id>")
@login_required(*STAFF)
def bin_detail(bin_id):
    db, cfg, t = get_db(), current_app.config, now()
    b = db.execute("SELECT * FROM bins WHERE id=?", (bin_id,)).fetchone()
    if b is None:
        return jsonify(error="not_found"), 404
    rows = db.execute("SELECT ts, fills FROM readings WHERE bin_id=? AND ts>=? ORDER BY ts", (bin_id, t - 86400)).fetchall()
    step = max(1, len(rows) // 96)
    history = [{"ts": r["ts"], "fills": fleet.parse_fills(r["fills"])} for r in rows[::step]]
    al = alerts.open_alert(db, bin_id)
    return jsonify(bin=_bin_dict(db, cfg, b, t), history=history, alert=_alert_dict(db, al) if al else None,
                   events=audit.recent(db, 12, target=bin_id))


@api.get("/api/alerts")
@login_required(*STAFF)
def alerts_list():
    db = get_db()
    rows = db.execute("SELECT * FROM alerts WHERE state!='emptied' OR closed_at>=? ORDER BY opened_at DESC LIMIT 100",
                      (now() - 86400,)).fetchall()
    trucks = [dict(r) for r in db.execute(
        "SELECT t.id, t.name, c.name AS company FROM trucks t JOIN companies c ON c.id=t.company_id")]
    return jsonify(alerts=[_alert_dict(db, a) for a in rows], trucks=trucks)


@api.post("/api/alerts/<int:alert_id>/state")
@login_required("admin", "operator", "collector")
def alert_state(alert_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    new_state = data.get("state")
    truck = data.get("truck_id") or None
    a = db.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if a is None:
        return jsonify(error="not_found"), 404
    if g.user["role"] == "collector":
        if _company_of_user(db) != a["company_id"] or new_state not in ("on_the_way", "emptied"):
            audit.log(db, g.user["username"], "alert_change", a["bin_id"], "collector not allowed", "refused")
            return jsonify(error="forbidden"), 403
        truck = g.user.get("truck_id")
    if truck and not db.execute("SELECT 1 FROM trucks WHERE id=?", (truck,)).fetchone():
        return jsonify(error="unknown truck"), 400
    if new_state == "notified":
        co = alerts.notify_alert(db, current_app.config, alert_id, g.user["username"])
        return jsonify(ok=bool(co), message="Company notified." if co else "No company serves this zone.")
    ok, msg = alerts.transition(db, alert_id, new_state, g.user["username"], truck)
    return jsonify(ok=ok, message=msg), (200 if ok else 409)


@api.get("/api/collector")
@login_required("collector", "admin", "operator")
def collector_feed():
    db = get_db()
    cid = _company_of_user(db)
    rows = db.execute("SELECT * FROM alerts WHERE state!='emptied' ORDER BY level='urgent' DESC, opened_at").fetchall()
    if g.user["role"] == "collector":
        rows = [a for a in rows if a["company_id"] == cid and a["state"] in ("notified", "on_the_way")]
    return jsonify(alerts=[_alert_dict(db, a) for a in rows], truck=g.user.get("truck_id"), user=g.user["username"])


# ----------------------------------------------------------------------------- copilot
@api.post("/api/copilot/ask")
@login_required(*STAFF)
def copilot_ask():
    text = (request.get_json(silent=True) or {}).get("text", "")
    if not isinstance(text, str) or not text.strip():
        return jsonify(error="empty"), 400
    return jsonify(copilot.ask(get_db(), current_app.config, g.user["username"], text))


@api.post("/api/plans/<int:plan_id>/<action>")
@login_required(*STAFF)
def plan_action(plan_id, action):
    db = get_db()
    if action == "approve":
        ok, msg = copilot.approve(db, current_app.config, plan_id, g.user["username"])
    elif action == "reject":
        ok, msg = copilot.reject(db, plan_id, g.user["username"])
    else:
        return jsonify(error="not_found"), 404
    return jsonify(ok=ok, message=msg), (200 if ok else 409)


@api.get("/api/alerts/<int:alert_id>/draft")
@login_required(*STAFF)
def alert_draft(alert_id):
    d = copilot.draft_email(get_db(), alert_id)
    return (jsonify(d) if d else (jsonify(error="not_found"), 404))


@api.get("/api/outbox")
@login_required(*STAFF)
def outbox():
    rows = get_db().execute("SELECT * FROM outbox ORDER BY id DESC LIMIT 20").fetchall()
    return jsonify(items=[dict(r) for r in rows])


# ----------------------------------------------------------------------------- devices and audit (admin)
@api.get("/api/devices")
@login_required("admin")
def devices():
    db = get_db()
    t = now()
    rows = []
    for d in db.execute("SELECT * FROM devices ORDER BY id"):
        n = db.execute("SELECT COUNT(*) c FROM bins WHERE device_id=?", (d["id"],)).fetchone()["c"]
        rows.append({"id": d["id"], "role": d["role"], "hw": d["hw"], "fingerprint": d["fingerprint"],
                     "bins": n, "last_seen": d["last_seen"], "revoked": bool(d["revoked"]),
                     "online": d["last_seen"] is not None and t - d["last_seen"] <= current_app.config["OFFLINE_AFTER_S"]})
    refused = [dict(r) for r in db.execute(
        "SELECT * FROM audit WHERE result='refused' ORDER BY id DESC LIMIT 8")]
    return jsonify(devices=rows, refused=refused, counters=counters(db), audit=audit.recent(db, 25),
                   chain=audit.verify(db))


@api.post("/api/devices/<device_id>/revoke")
@login_required("admin")
def device_revoke(device_id):
    db = get_db()
    cur = db.execute("UPDATE devices SET revoked=1 WHERE id=?", (device_id,))
    if not cur.rowcount:
        return jsonify(error="not_found"), 404
    audit.log(db, g.user["username"], "device_revoked", device_id)
    return jsonify(ok=True)


@api.get("/api/audit/verify")
@login_required("admin")
def audit_verify():
    return jsonify(audit.verify(get_db()))


# ----------------------------------------------------------------------------- ops endpoints
ops = Blueprint("ops", __name__)


@ops.get("/healthz")
def healthz():
    return jsonify(status="ok")


@ops.get("/readyz")
def readyz():
    try:
        get_db().execute("SELECT 1").fetchone()
        return jsonify(status="ready")
    except Exception:   # noqa: BLE001 - any failure means not ready
        return jsonify(status="db_unavailable"), 503


@ops.get("/metrics")
def metrics():
    token = current_app.config["METRICS_TOKEN"]
    if token:
        sent = request.headers.get("Authorization", "")
        if not hmac.compare_digest(sent.encode(), f"Bearer {token}".encode()):
            return Response("unauthorized\n", 401)
    db, cfg, t = get_db(), current_app.config, now()
    bins = db.execute("SELECT * FROM bins").fetchall()
    lines = ["# HELP citybin_bins Bins by status", "# TYPE citybin_bins gauge"]
    for s in ("ok", "warn", "urgent", "offline"):
        lines.append(f'citybin_bins{{status="{s}"}} {sum(1 for b in bins if fleet.status_of(b, cfg, t) == s)}')
    open_n = db.execute("SELECT COUNT(*) c FROM alerts WHERE state!='emptied'").fetchone()["c"]
    lines += ["# TYPE citybin_open_alerts gauge", f"citybin_open_alerts {open_n}"]
    for name, val in sorted(counters(db).items()):
        lines += [f"# TYPE citybin_{name}_total counter", f"citybin_{name}_total {val}"]
    return Response("\n".join(lines) + "\n", mimetype="text/plain; version=0.0.4")
