"""Authentication (people and devices), CSRF, rate limiting and security headers."""
import functools
import hmac
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque

from flask import current_app, g, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash

from . import audit, crypto
from .db import bump, get_db, now

log = logging.getLogger("citybin.security")

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")
_NONCE_RE = re.compile(r"^[0-9a-f]{16,64}$")
_SIG_RE = re.compile(r"^[0-9a-f]{64}$")
# A password hash that can never match: keeps login timing uniform for unknown users.
DUMMY_HASH = "scrypt:32768:8:1$dummy$" + "0" * 128


class RateLimiter:
    """In-memory sliding window. Fine for one process (see docs/SECURITY.md for the limit)."""

    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int) -> bool:
        t = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and t - q[0] > window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(t)
            return True

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip() -> str:
    return request.remote_addr or "?"


# ----------------------------------------------------------------------------- devices
def _secretbox() -> crypto.SecretBox:
    return current_app.extensions["secretbox"]


def device_secret(row) -> str:
    return _secretbox().open(row["secret_enc"]).decode()


def _refuse(reason: str, device_id: str = "?"):
    db = get_db()
    bump(db, "messages_refused")
    # Audit at most one refusal per device and reason per minute, so an attacker cannot flood the log.
    if limiter.allow(f"refuse:{device_id}:{reason}", limit=1, window_s=60):
        audit.log(db, f"device:{device_id[:40]}", "message_refused", detail=f"{reason} from {client_ip()}",
                  result="refused")
    return jsonify(error="unauthorized"), 401


def require_device(fn):
    """Request must be signed by a registered, non-revoked device."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        h = request.headers
        device_id, ts_raw = h.get("X-Device-Id", ""), h.get("X-Timestamp", "")
        nonce, sig = h.get("X-Nonce", ""), h.get("X-Signature", "")
        if not (_ID_RE.match(device_id) and _NONCE_RE.match(nonce) and _SIG_RE.match(sig)
                and ts_raw.isdigit() and len(ts_raw) <= 12):
            return _refuse("malformed headers")
        ts = int(ts_raw)
        if abs(now() - ts) > current_app.config["MAX_CLOCK_SKEW_S"]:
            return _refuse("clock skew", device_id)

        db = get_db()
        dev = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        secret = device_secret(dev) if dev else "0" * 64   # dummy key keeps timing similar
        target = request.path + (("?" + request.query_string.decode("latin-1")) if request.query_string else "")
        body = request.get_data(cache=True)
        canon = crypto.canonical_string(device_id, ts, nonce, request.method, target, crypto.sha256_hex(body))
        if dev is None or not crypto.safe_equal(crypto.sign(secret, canon), sig):
            return _refuse("bad signature", device_id)
        if dev["revoked"]:
            return _refuse("revoked key", device_id)
        if not limiter.allow(f"dev:{device_id}", limit=120, window_s=60):
            return jsonify(error="rate_limited"), 429
        try:   # replay protection: each (device, nonce) is accepted once
            db.execute("INSERT INTO nonces(device_id, nonce, ts) VALUES (?,?,?)", (device_id, nonce, ts))
        except sqlite3.IntegrityError:
            return _refuse("replayed nonce", device_id)
        db.execute("DELETE FROM nonces WHERE ts < ?", (now() - 2 * current_app.config["MAX_CLOCK_SKEW_S"],))
        db.execute("UPDATE devices SET last_seen=? WHERE id=?", (now(), device_id))
        bump(db, "messages_verified")
        g.device, g.device_secret, g.device_nonce = dev, secret, nonce
        return fn(*args, **kwargs)

    return wrapper


# ----------------------------------------------------------------------------- people
def csrf_token() -> str:
    tok = session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf"] = tok
    return tok


def _csrf_ok() -> bool:
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    real = session.get("csrf", "")
    return bool(sent) and bool(real) and hmac.compare_digest(sent.encode(), real.encode())


def current_user():
    if "user" not in session:
        return None
    return {"username": session["user"], "role": session.get("role"), "truck_id": session.get("truck_id")}


def login_required(*roles):
    """Decorator. With roles: the user must have one of them. Mutating requests need a CSRF token."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                if request.path.startswith("/api/"):
                    return jsonify(error="login_required"), 401
                return redirect(url_for("web.login", next=request.path))
            if roles and user["role"] not in roles:
                if request.path.startswith("/api/"):
                    return jsonify(error="forbidden"), 403
                return redirect(url_for("web.home"))
            if request.method in ("POST", "PUT", "PATCH", "DELETE") and not _csrf_ok():
                return jsonify(error="csrf"), 403
            g.user = user
            return fn(*args, **kwargs)

        return wrapper

    return deco


def try_login(username: str, password: str):
    """Returns (user_row | None, message). Applies per-IP rate limit and per-user lockout."""
    db = get_db()
    if not limiter.allow(f"login:{client_ip()}", limit=10, window_s=300):
        return None, "Too many attempts. Wait a few minutes."
    row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if row and row["locked_until"] > now():
        check_password_hash(DUMMY_HASH, password)
        audit.log(db, username, "login", detail="account locked", result="refused")
        return None, "Too many wrong passwords. Try again in a few minutes."
    ok = check_password_hash(row["password_hash"] if row else DUMMY_HASH, password)
    if row and ok:
        db.execute("UPDATE users SET failed_logins=0, locked_until=0 WHERE username=?", (username,))
        audit.log(db, username, "login", detail=f"from {client_ip()}")
        return row, ""
    if row:
        fails = row["failed_logins"] + 1
        lock = now() + 300 if fails >= 5 else 0
        db.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE username=?",
                   (0 if lock else fails, lock, username))
    audit.log(db, username[:40] or "?", "login", detail=f"wrong credentials from {client_ip()}", result="refused")
    return None, "Wrong username or password."


# ----------------------------------------------------------------------------- headers
def add_security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    if request.path.startswith("/api/") or request.path in ("/", "/login"):
        resp.headers["Cache-Control"] = "no-store"
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return resp
