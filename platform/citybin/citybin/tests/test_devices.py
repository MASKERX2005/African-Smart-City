import time

from citybin import crypto

from .conftest import db_of, signed


def fills(app, bid):
    c = db_of(app)
    try:
        return c.execute("SELECT last_fill FROM bins WHERE id=?", (bid,)).fetchone()["last_fill"]
    finally:
        c.close()


def test_valid_message_is_accepted_and_response_is_signed(client, app):
    r = signed(client, app, "ESP-1", {"bin": "B-001", "fill": [10, 20, 30, 40]})
    assert r.status_code == 200 and r.json["accepted"] == 1
    want = crypto.response_signature(app.secrets["ESP-1"], r.request.headers["X-Nonce"], r.data)
    assert r.headers["X-Response-Signature"] == want
    assert fills(app, "B-001") == "[10, 20, 30, 40]"


def test_forged_body_is_refused(client, app):
    import hashlib
    import secrets
    signed_body = b'{"bin":"B-001","fill":[1,2,3,4]}'
    nonce, ts = secrets.token_hex(12), int(time.time())
    sig = crypto.sign(app.secrets["ESP-1"], crypto.canonical_string(
        "ESP-1", ts, nonce, "POST", "/api/v1/ingest", hashlib.sha256(signed_body).hexdigest()))
    r = client.post("/api/v1/ingest", data=b'{"bin":"B-001","fill":[0,0,0,0]}', content_type="application/json",
                    headers={"X-Device-Id": "ESP-1", "X-Timestamp": str(ts), "X-Nonce": nonce, "X-Signature": sig})
    assert r.status_code == 401


def test_wrong_key_unknown_device_and_malformed_all_look_the_same(client, app):
    p = {"bin": "B-001", "fill": [1, 1, 1, 1]}
    a = signed(client, app, "ESP-1", p, secret="0" * 64)
    b = signed(client, app, "NOPE-9", p, secret="1" * 64)
    c = client.post("/api/v1/ingest", json=p)
    assert (a.status_code, b.status_code, c.status_code) == (401, 401, 401)
    assert a.json == b.json == c.json == {"error": "unauthorized"}


def test_replay_is_refused(client, app):
    p = {"bin": "B-001", "fill": [5, 5, 5, 5]}
    assert signed(client, app, "ESP-1", p, nonce="a" * 24).status_code == 200
    assert signed(client, app, "ESP-1", p, nonce="a" * 24).status_code == 401


def test_old_timestamp_is_refused(client, app):
    r = signed(client, app, "ESP-1", {"bin": "B-001", "fill": [5, 5, 5, 5]}, ts=int(time.time()) - 4000)
    assert r.status_code == 401


def test_revoked_device_is_refused(client, app):
    c = db_of(app)
    c.execute("UPDATE devices SET revoked=1 WHERE id='ESP-1'")
    c.close()
    assert signed(client, app, "ESP-1", {"bin": "B-001", "fill": [5, 5, 5, 5]}).status_code == 401


def test_device_cannot_report_for_another_devices_bin(client, app):
    r = signed(client, app, "ESP-1", {"bin": "B-002", "fill": [99]})
    assert r.status_code == 200 and r.json["accepted"] == 0 and r.json["rejected"] == ["B-002"]
    assert fills(app, "B-002") is None


def test_input_validation(client, app):
    for bad in ({"bin": "B-001", "fill": [101]}, {"bin": "B-001", "fill": []}, {"bin": "B-001", "fill": "x"},
                {"bin": "B-001", "fill": [True]}, {"bin": 5, "fill": [1]}, {"readings": []}):
        assert signed(client, app, "ESP-1", bad).status_code == 400, bad


def test_refusals_are_audited_but_not_flooded(client, app):
    for _ in range(5):
        signed(client, app, "ESP-1", {"bin": "B-001", "fill": [1, 1, 1, 1]}, secret="f" * 64)
    c = db_of(app)
    n = c.execute("SELECT COUNT(*) c FROM audit WHERE action='message_refused'").fetchone()["c"]
    c.close()
    assert n == 1
