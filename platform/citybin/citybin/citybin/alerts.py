"""Alert engine: turns sensor readings into pickup alerts and moves them through the workflow.

    detected --notify--> notified --on the way--> on_the_way --emptied--> emptied
        (any open state can also be closed as emptied: manually, or automatically when the bin is
         read as nearly empty again)

Rules (all thresholds are configurable):
    fill >= WARN_PCT    open an alert and tell the company that serves the zone (email)
    fill >= URGENT_PCT  alert becomes urgent: SMS as well; the bin firmware locks the lid
    no answer for ESCALATE_AFTER_S  repeat the message and copy the supervisor
    worst compartment < EMPTIED_BELOW_PCT  alert closes by itself (the bin was emptied)
"""
from . import audit, fleet, notify
from .db import bump, now

NEXT_STATES = {
    "detected": {"notified", "on_the_way", "emptied"},
    "notified": {"on_the_way", "emptied"},
    "on_the_way": {"emptied"},
}


def open_alert(db, bin_id: str):
    return db.execute("SELECT * FROM alerts WHERE bin_id=? AND state!='emptied' ORDER BY id DESC LIMIT 1",
                      (bin_id,)).fetchone()


def _bin(db, bin_id: str):
    return db.execute("SELECT * FROM bins WHERE id=?", (bin_id,)).fetchone()


def _message(bin_row, alert, comp_name: str, urgent: bool, repeat: bool = False) -> tuple[str, str]:
    label = fleet.comp_label(comp_name)
    head = ("REPEAT. " if repeat else "") + ("Urgent pickup" if urgent else "Pickup needed")
    subject = f"{head}: bin {bin_row['id']}, {bin_row['place']}"
    lines = [
        f"Hello, the {label.lower()} compartment of bin {bin_row['id']} ({bin_row['place']}, zone "
        f"{bin_row['zone']}) is {alert['fill']}% full.",
    ]
    if urgent:
        lines.append("The lid is locked until the bin is emptied. Please empty it as soon as you can.")
    else:
        lines.append("Please schedule it for your next round.")
    lines.append("Thank you. CityBin Copilot, waste department.")
    return subject, "\n".join(lines)


def notify_alert(db, cfg, alert_id: int, actor: str, repeat: bool = False, copy_supervisor: bool = False):
    alert = db.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if alert is None or alert["state"] == "emptied":
        return None
    bin_row = _bin(db, alert["bin_id"])
    company = (db.execute("SELECT * FROM companies WHERE id=?", (alert["company_id"],)).fetchone()
               if alert["company_id"] else fleet.company_for_zone(db, bin_row["zone"]))
    if company is None:
        audit.log(db, actor, "notify", alert["bin_id"], "no company serves this zone", "failed")
        return None
    names = fleet.comp_names(bin_row)
    comp_name = names[alert["comp"]] if alert["comp"] < len(names) else "general"
    urgent = alert["level"] == "urgent"
    subject, body = _message(bin_row, alert, comp_name, urgent, repeat)
    notify.queue(db, cfg, "email", company["email"], subject, body, alert_id)
    if urgent and company["phone"]:
        notify.queue(db, cfg, "sms", company["phone"], subject, body[:160], alert_id)
    if copy_supervisor:
        notify.queue(db, cfg, "email", cfg["SUPERVISOR_EMAIL"], "[Escalation] " + subject, body, alert_id)
    new_state = alert["state"] if alert["state"] in ("on_the_way",) else "notified"
    db.execute("UPDATE alerts SET state=?, notified_at=?, company_id=? WHERE id=?",
               (new_state, now(), company["id"], alert_id))
    bump(db, "notifications_sent")
    audit.log(db, actor, "notify", bin_row["id"], f"{company['name']} told by "
              + ("email and SMS" if urgent and company["phone"] else "email")
              + (", supervisor copied" if copy_supervisor else ""))
    return company


def _open(db, cfg, bin_row, comp: int, fill: int, predicted: bool = False):
    level = "urgent" if fill >= cfg["URGENT_PCT"] else "warn"
    company = fleet.company_for_zone(db, bin_row["zone"])
    cur = db.execute(
        "INSERT INTO alerts(bin_id,comp,level,state,fill,opened_at,company_id,predicted) VALUES (?,?,?,?,?,?,?,?)",
        (bin_row["id"], comp, level, "detected", fill, now(), company["id"] if company else None,
         1 if predicted else 0))
    alert_id = cur.lastrowid
    bump(db, "alerts_opened")
    names = fleet.comp_names(bin_row)
    label = fleet.comp_label(names[comp] if comp < len(names) else "general")
    audit.log(db, "system", "alert_opened", bin_row["id"], f"{label} at {fill}% ({level})")
    return alert_id


def evaluate(db, cfg, bin_row, fills: list[int]) -> None:
    """Called after every accepted reading."""
    idx, w = fleet.worst(fills)
    if w < 0:
        return
    alert = open_alert(db, bin_row["id"])

    if alert is not None and w < cfg["EMPTIED_BELOW_PCT"] and not alert["predicted"]:
        close(db, alert["id"], "system", "bin read as empty again")
        return
    if alert is not None and alert["predicted"] and w < cfg["EMPTIED_BELOW_PCT"]:
        close(db, alert["id"], "system", "bin emptied")
        return

    if alert is None:
        if w >= cfg["WARN_PCT"]:
            alert_id = _open(db, cfg, bin_row, idx, w)
            if cfg["AUTO_NOTIFY"]:
                notify_alert(db, cfg, alert_id, "system")
        return

    # existing open alert: keep its numbers fresh and escalate warn -> urgent
    new_level = "urgent" if w >= cfg["URGENT_PCT"] else alert["level"]
    db.execute("UPDATE alerts SET fill=?, comp=?, level=? WHERE id=?", (w, idx, new_level, alert["id"]))
    if new_level == "urgent" and alert["level"] == "warn":
        audit.log(db, "system", "alert_urgent", bin_row["id"], f"reached {w}%")
        if cfg["AUTO_NOTIFY"]:
            notify_alert(db, cfg, alert["id"], "system", repeat=True)


def ensure_alert(db, cfg, bin_id: str, actor: str, predicted: bool = True):
    """Used by approved copilot plans: make sure the bin has an open alert, even if not yet at 80%."""
    alert = open_alert(db, bin_id)
    if alert is not None:
        return alert["id"]
    bin_row = _bin(db, bin_id)
    idx, w = fleet.worst(fleet.parse_fills(bin_row["last_fill"]))
    return _open(db, cfg, bin_row, idx, max(w, 0), predicted=predicted)


def transition(db, alert_id: int, new_state: str, actor: str, truck_id: str | None = None):
    """Returns (ok, message)."""
    alert = db.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if alert is None:
        return False, "no such alert"
    if new_state not in NEXT_STATES.get(alert["state"], set()):
        return False, f"cannot go from {alert['state']} to {new_state}"
    if new_state == "emptied":
        return close(db, alert_id, actor, "marked as emptied")
    db.execute("UPDATE alerts SET state=?, ack_at=?, truck_id=COALESCE(?, truck_id) WHERE id=?",
               (new_state, now(), truck_id, alert_id))
    audit.log(db, actor, f"alert_{new_state}", alert["bin_id"], f"truck {truck_id}" if truck_id else "")
    return True, "ok"


def close(db, alert_id: int, actor: str, detail: str):
    alert = db.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if alert is None or alert["state"] == "emptied":
        return False, "already closed"
    db.execute("UPDATE alerts SET state='emptied', closed_at=? WHERE id=?", (now(), alert_id))
    bump(db, "alerts_closed")
    audit.log(db, actor, "alert_emptied", alert["bin_id"], detail)
    return True, "ok"


def run_escalations(db, cfg) -> int:
    """Repeat the message, and copy the supervisor, when a company has not reacted in time."""
    cutoff = now() - cfg["ESCALATE_AFTER_S"]
    rows = db.execute("SELECT id FROM alerts WHERE state='notified' AND escalated=0 AND notified_at<=?",
                      (cutoff,)).fetchall()
    for r in rows:
        notify_alert(db, cfg, r["id"], "system", repeat=True, copy_supervisor=True)
        db.execute("UPDATE alerts SET escalated=1 WHERE id=?", (r["id"],))
        bump(db, "alerts_escalated")
    return len(rows)
