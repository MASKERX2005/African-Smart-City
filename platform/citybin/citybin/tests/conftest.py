import hashlib
import json
import secrets
import time

import pytest
from werkzeug.security import generate_password_hash

from citybin import create_app, crypto
from citybin.db import connect, now
from citybin.security import limiter


@pytest.fixture()
def app(tmp_path):
    limiter.reset()
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "SECRET_KEY": "test-secret", "MASTER_KEY": "test-master",
                      "RUN_BACKGROUND": False, "TESTING": True})
    conn = connect(app.config["DATABASE"])
    box = app.extensions["secretbox"]
    conn.execute("INSERT INTO companies VALUES ('CO-1','Clean Co','clean@x.example','+2126','North')")
    conn.execute("INSERT INTO companies VALUES ('CO-2','Other Co','other@x.example','','South')")
    conn.execute("INSERT INTO trucks VALUES ('T-1','Truck 1','CO-1')")
    conn.execute("INSERT INTO trucks VALUES ('T-2','Truck 2','CO-2')")
    for name, role, truck in (("adm", "admin", None), ("opr", "operator", None), ("col", "collector", "T-1"),
                              ("col2", "collector", "T-2")):
        conn.execute("INSERT INTO users(username,password_hash,role,truck_id,created_at) VALUES (?,?,?,?,?)",
                     (name, generate_password_hash("correct-horse-1"), role, truck, now()))
    app.secrets = {}
    for dev in ("ESP-1", "ESP-2"):
        sec = secrets.token_hex(32)
        app.secrets[dev] = sec
        conn.execute("INSERT INTO devices(id,role,secret_enc,fingerprint,hw,created_at) VALUES (?,?,?,?,?,?)",
                     (dev, "bin", box.seal(sec.encode()), crypto.fingerprint(sec), "esp32", now()))
    conn.execute("INSERT INTO bins(id,place,zone,device_id,comp_names,created_at) VALUES "
                 "('B-001','Main square','North','ESP-1','plastic,glass,paper_carton,other',?)", (now(),))
    conn.execute("INSERT INTO bins(id,place,zone,device_id,comp_names,created_at) VALUES "
                 "('B-002','Harbor','South','ESP-2','general',?)", (now(),))
    conn.close()
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


def db_of(app):
    return connect(app.config["DATABASE"])


def signed(client, app, dev, payload, *, secret=None, ts=None, nonce=None, raw=None, path="/api/v1/ingest"):
    body = raw if raw is not None else json.dumps(payload, separators=(",", ":")).encode()
    ts = int(time.time()) if ts is None else ts
    nonce = nonce or secrets.token_hex(12)
    sig = crypto.sign(secret or app.secrets[dev], crypto.canonical_string(
        dev, ts, nonce, "POST", path, hashlib.sha256(body).hexdigest()))
    return client.post(path, data=body, content_type="application/json", headers={
        "X-Device-Id": dev, "X-Timestamp": str(ts), "X-Nonce": nonce, "X-Signature": sig})


def login(client, user="adm", pw="correct-horse-1"):
    r = client.get("/login")
    tok = r.get_data(as_text=True).split('name="csrf_token" value="')[1].split('"')[0]
    r = client.post("/login", data={"username": user, "password": pw, "csrf_token": tok})
    with client.session_transaction() as s:
        return s.get("csrf"), r
