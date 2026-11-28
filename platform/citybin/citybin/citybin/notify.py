"""Notifications. Email and SMS are written to an outbox table (simulated delivery, so the demo needs
no mail server). If CITYBIN_WEBHOOK_URL is set, every message is also POSTed there, HMAC-signed,
so a real gateway (SMTP relay, SMS provider, Slack, ...) can be plugged in without touching this code."""
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request

from .db import now

log = logging.getLogger("citybin.notify")


def queue(db, cfg, channel: str, to_addr: str, subject: str, body: str, alert_id: int | None = None) -> int:
    cur = db.execute(
        "INSERT INTO outbox(ts,channel,to_addr,subject,body,alert_id,status) VALUES (?,?,?,?,?,?,?)",
        (now(), channel, to_addr, subject, body, alert_id, "simulated"))
    oid = cur.lastrowid
    if cfg.get("WEBHOOK_URL"):
        status = _post_webhook(cfg, {"id": oid, "channel": channel, "to": to_addr, "subject": subject,
                                     "body": body, "alert_id": alert_id})
        db.execute("UPDATE outbox SET status=? WHERE id=?", (status, oid))
    return oid


def _post_webhook(cfg, payload: dict) -> str:
    url = cfg["WEBHOOK_URL"]
    if not url.startswith(("http://", "https://")):
        return "failed"
    data = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(cfg.get("WEBHOOK_SECRET", "").encode(), data, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "X-CityBin-Signature": sig})
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:  # nosec B310
            return "sent" if 200 <= resp.status < 300 else "failed"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.warning("webhook failed: %s", exc)
        return "failed"
