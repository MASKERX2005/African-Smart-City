"""The copilot. A transparent rule-based assistant (no external AI service, so the demo works offline).

It reads the same data as the dashboard, answers questions in plain words, and PROPOSES pickup plans.
A plan changes nothing until a person approves it: approving notifies the company and assigns a truck.
"""
import json
import math
import re

from . import alerts, audit, fleet
from .db import now


def _bins_view(db, cfg):
    t = now()
    out = []
    for b in db.execute("SELECT * FROM bins ORDER BY id"):
        fills = fleet.parse_fills(b["last_fill"])
        idx, w = fleet.worst(fills)
        fc = fleet.forecast(db, b, cfg, t)
        out.append({"row": b, "id": b["id"], "place": b["place"], "zone": b["zone"], "x": b["map_x"],
                    "y": b["map_y"], "fills": fills, "worst": w, "worst_idx": idx,
                    "status": fleet.status_of(b, cfg, t), "eta_h": fc["best_eta_h"],
                    "alert": alerts.open_alert(db, b["id"])})
    return out


def candidates(db, cfg, horizon_h: float = 2.0):
    """Bins worth emptying now: at the warning level, or forecast to hit the urgent level soon."""
    res = []
    for v in _bins_view(db, cfg):
        if v["status"] == "offline" or v["worst"] < 0:
            continue
        soon = v["eta_h"] is not None and v["eta_h"] <= horizon_h and v["worst"] >= 50
        if v["worst"] >= cfg["WARN_PCT"] or soon:
            res.append(v)
    res.sort(key=lambda v: (-v["worst"], v["id"]))
    return res


def _route(items):
    """Nearest-neighbour order, starting from the fullest bin (a sensible, explainable heuristic)."""
    left = list(items)
    if not left:
        return []
    cur = left.pop(0)
    order = [cur]
    while left:
        nxt = min(left, key=lambda v: math.hypot(v["x"] - cur["x"], v["y"] - cur["y"]))
        left.remove(nxt)
        order.append(nxt)
        cur = nxt
    return order


def _label(v):
    names = fleet.comp_names(v["row"])
    comp = names[v["worst_idx"]] if v["worst_idx"] < len(names) else "general"
    return f"{v['id']} {v['place']} ({fleet.comp_label(comp).lower()} {v['worst']}%)"


def make_plans(db, cfg, actor: str, only_zone: str | None = None):
    """One pending plan per company. Returns list of plan dicts."""
    pending = set()
    for r in db.execute("SELECT bins FROM plans WHERE status='pending'"):
        pending.update(json.loads(r["bins"]))
    cands = [v for v in candidates(db, cfg) if v["id"] not in pending
             and (only_zone is None or v["zone"].lower() == only_zone.lower())]
    by_company = {}
    for v in cands:
        c = fleet.company_for_zone(db, v["zone"])
        by_company.setdefault(c["id"] if c else None, []).append(v)
    plans = []
    for cid, items in by_company.items():
        order = _route(items)
        truck = None
        if cid:
            busy = {r["truck_id"] for r in db.execute(
                "SELECT truck_id FROM alerts WHERE state='on_the_way' AND truck_id IS NOT NULL")}
            for t in db.execute("SELECT * FROM trucks WHERE company_id=? ORDER BY id", (cid,)):
                if t["id"] not in busy:
                    truck = t["id"]
                    break
        company = db.execute("SELECT name FROM companies WHERE id=?", (cid,)).fetchone() if cid else None
        cname = company["name"] if company else "no company"
        summary = (f"{len(order)} bin{'s' if len(order) != 1 else ''} for {cname}"
                   + (f", truck {truck}" if truck else "") + ": " + "; ".join(_label(v) for v in order))
        cur = db.execute(
            "INSERT INTO plans(ts,created_by,company_id,truck_id,bins,summary,status) VALUES (?,?,?,?,?,?,'pending')",
            (now(), actor, cid, truck, json.dumps([v["id"] for v in order]), summary))
        plans.append({"id": cur.lastrowid, "company": cname, "truck": truck, "bins": [v["id"] for v in order],
                      "summary": summary})
    if plans:
        audit.log(db, actor, "plan_proposed", "", f"{len(plans)} plan(s), {len(cands)} bins")
    return plans


def approve(db, cfg, plan_id: int, actor: str):
    plan = db.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    if plan is None:
        return False, "no such plan"
    if plan["status"] != "pending":
        return False, f"plan already {plan['status']}"
    done = 0
    for bid in json.loads(plan["bins"]):
        alert_id = alerts.ensure_alert(db, cfg, bid, actor, predicted=True)
        db.execute("UPDATE alerts SET company_id=COALESCE(company_id, ?) WHERE id=?", (plan["company_id"], alert_id))
        alerts.notify_alert(db, cfg, alert_id, actor)
        if plan["truck_id"]:
            alerts.transition(db, alert_id, "on_the_way", actor, plan["truck_id"])
        done += 1
    db.execute("UPDATE plans SET status='approved' WHERE id=?", (plan_id,))
    audit.log(db, actor, "plan_approved", "", f"plan {plan_id}, {done} bins")
    return True, f"Plan approved: {done} bin(s) notified."


def reject(db, plan_id: int, actor: str):
    cur = db.execute("UPDATE plans SET status='rejected' WHERE id=? AND status='pending'", (plan_id,))
    if cur.rowcount:
        audit.log(db, actor, "plan_rejected", "", f"plan {plan_id}")
        return True, "Plan rejected."
    return False, "no pending plan with that id"


# ----------------------------------------------------------------------------- chat
_BIN_RE = re.compile(r"\b([A-Za-z]{1,3}-?\d{2,4})\b")


def _find_bin(db, text: str):
    for m in _BIN_RE.finditer(text):
        tok = m.group(1).upper()
        for cand in (tok, tok if "-" in tok else re.sub(r"^([A-Z]+)(\d+)$", r"\1-\2", tok)):
            row = db.execute("SELECT * FROM bins WHERE id=?", (cand,)).fetchone()
            if row:
                return row
    return None


def ask(db, cfg, actor: str, text: str) -> dict:
    text = (text or "").strip()[:400]
    low = text.lower()
    t = now()
    reply, plans = "", []

    b = _find_bin(db, text)
    if b is not None:
        fills = fleet.parse_fills(b["last_fill"])
        names = fleet.comp_names(b)
        fc = fleet.forecast(db, b, cfg, t)
        st = fleet.status_of(b, cfg, t)
        parts = ", ".join(f"{fleet.comp_label(n).lower()} {f}%" if f >= 0 else f"{fleet.comp_label(n).lower()} sensor fault"
                          for n, f in zip(names, fills, strict=False)) or "no reading yet"
        reply = f"Bin {b['id']} ({b['place']}, zone {b['zone']}) is {st}. {parts}. {fleet.eta_text(fc['best_eta_h'])}."
        al = alerts.open_alert(db, b["id"])
        if al:
            reply += f" Open alert: {al['state'].replace('_', ' ')}."
    elif any(k in low for k in ("offline", "broken", "silent", "health", "not responding")):
        off = [r for r in db.execute("SELECT * FROM bins ORDER BY id") if fleet.is_offline(r, cfg, t)]
        reply = ("All bins are reporting." if not off else
                 f"{len(off)} bin(s) are not reporting: " + ", ".join(f"{r['id']} ({r['place']})" for r in off)
                 + ". Check power and signal on site.")
    elif any(k in low for k in ("plan", "route", "collect", "empty", "dispatch", "vacuum", "pickup", "send")):
        zone = None
        for z in {r["zone"] for r in db.execute("SELECT zone FROM bins")}:
            if z.lower() in low:
                zone = z
        plans = make_plans(db, cfg, actor, zone)
        if not plans:
            reply = ("Nothing new to plan: every bin that needs emptying is already in a plan waiting "
                     "for approval, or none is above the warning level.")
        else:
            n = sum(len(p["bins"]) for p in plans)
            reply = (f"I propose {len(plans)} plan(s) covering {n} bin(s). Nothing is sent until you approve. "
                     "Approving tells the company and assigns the truck.")
    elif any(k in low for k in ("soon", "forecast", "predict", "next", "later", "will")):
        rows = [v for v in _bins_view(db, cfg) if v["eta_h"] is not None and v["status"] != "offline"]
        rows.sort(key=lambda v: v["eta_h"])
        if not rows:
            reply = "No bin is filling fast enough to need attention in the next hours."
        else:
            reply = "Filling fastest: " + "; ".join(
                f"{v['id']} {v['place']}: {fleet.eta_text(v['eta_h']).lower()}" for v in rows[:5]) + "."
    elif any(k in low for k in ("full", "urgent", "worst", "overload", "saturat", "need")):
        c = candidates(db, cfg, horizon_h=0)
        reply = ("No bin is above the warning level." if not c else
                 f"{len(c)} bin(s) need emptying: " + "; ".join(_label(v) for v in c[:6]) + ".")
    else:
        v = _bins_view(db, cfg)
        urgent = sum(1 for x in v if x["status"] == "urgent")
        warn = sum(1 for x in v if x["status"] == "warn")
        off = sum(1 for x in v if x["status"] == "offline")
        reply = (f"{len(v)} bins: {urgent} urgent, {warn} to empty soon, {off} offline. "
                 "Ask me things like: which bins are full, what is filling fast, plan a pickup, "
                 "status of B-014, or which bins are offline.")
    audit.log(db, actor, "copilot_ask", "", text[:120])
    return {"reply": reply, "plans": plans}


def draft_email(db, cfg, alert_id: int):
    al = db.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if al is None:
        return None
    b = db.execute("SELECT * FROM bins WHERE id=?", (al["bin_id"],)).fetchone()
    names = fleet.comp_names(b)
    name = names[al["comp"]] if al["comp"] < len(names) else "general"
    subject, body = alerts._message(b, al, name, al["level"] == "urgent")
    return {"subject": subject, "body": body}
