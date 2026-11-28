"""Device ingest: POST /api/v1/ingest, signed by the device (see crypto.py for the scheme).

Body (JSON), one of:
    {"bin": "B-014", "fill": [62, 40, 88, 15], "locked": 0, "rssi": -61, "fw": "1.2"}
    {"readings": [ {...as above...}, ... ]}          (a gateway reporting for several bins)
`fill` has 1 to 4 numbers (percent, -1 = sensor fault). An Arduino Uno R3 bin with one ultrasonic
sensor sends 1 number; an ESP32 bin with four sends 4. A device may only report for its own bins.
"""
import json

from flask import Blueprint, Response, current_app, g, request

from . import alerts, audit, crypto
from .db import bump, get_db, now
from .security import require_device

bp = Blueprint("ingest", __name__)
MAX_READINGS = 50


def _valid(item) -> tuple[bool, str]:
    if not isinstance(item, dict):
        return False, "reading must be an object"
    bid, fill = item.get("bin"), item.get("fill")
    if not isinstance(bid, str) or not (3 <= len(bid) <= 40):
        return False, "bad bin id"
    if not isinstance(fill, list) or not (1 <= len(fill) <= 4):
        return False, "fill must have 1 to 4 values"
    if not all(isinstance(x, int) and not isinstance(x, bool) and -1 <= x <= 100 for x in fill):
        return False, "fill values must be integers from -1 to 100"
    return True, ""


def _signed(payload: dict, status: int = 200) -> Response:
    body = json.dumps(payload, separators=(",", ":")).encode()
    resp = Response(body, status=status, mimetype="application/json")
    resp.headers["X-Response-Signature"] = crypto.response_signature(g.device_secret, g.device_nonce, body)
    return resp


@bp.post("/api/v1/ingest")
@require_device
def ingest():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _signed({"ok": False, "error": "invalid json"}, 400)
    items = data["readings"] if isinstance(data.get("readings"), list) else [data]
    if not items or len(items) > MAX_READINGS:
        return _signed({"ok": False, "error": "1 to 50 readings per message"}, 400)
    for it in items:
        ok, why = _valid(it)
        if not ok:
            return _signed({"ok": False, "error": why}, 400)

    db, cfg, dev = get_db(), current_app.config, g.device
    accepted, rejected = 0, []
    t = now()
    for it in items:
        b = db.execute("SELECT * FROM bins WHERE id=?", (it["bin"],)).fetchone()
        if b is None or b["device_id"] != dev["id"]:
            rejected.append(it["bin"])
            bump(db, "readings_rejected")
            audit.log(db, f"device:{dev['id']}", "reading_rejected", it["bin"][:40],
                      "device does not own this bin", "refused")
            continue
        fills = it["fill"]
        n_comp = len([c for c in (b["comp_names"] or "").split(",") if c])
        fills = (fills + [-1] * n_comp)[:n_comp] if n_comp else fills
        raw = json.dumps(fills)
        db.execute("INSERT INTO readings(bin_id,ts,fills) VALUES (?,?,?)", (b["id"], t, raw))
        db.execute("UPDATE bins SET last_fill=?, last_seen=?, locked=?, rssi=?, fw=? WHERE id=?",
                   (raw, t, 1 if it.get("locked") else 0,
                    it["rssi"] if isinstance(it.get("rssi"), int) else None,
                    str(it.get("fw", ""))[:16] or None, b["id"]))
        alerts.evaluate(db, cfg, db.execute("SELECT * FROM bins WHERE id=?", (b["id"],)).fetchone(), fills)
        accepted += 1
    bump(db, "readings_accepted", accepted)
    if t % 50 == 0:   # cheap housekeeping: keep a week of history
        db.execute("DELETE FROM readings WHERE ts < ?", (t - 7 * 86400,))
    return _signed({"ok": True, "accepted": accepted, "rejected": rejected, "ts": t})
