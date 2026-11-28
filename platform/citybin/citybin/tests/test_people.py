from citybin import audit

from .conftest import db_of, login, signed


def post(client, url, tok, **kw):
    return client.post(url, headers={"X-CSRF-Token": tok}, **kw)


def test_pages_need_login(client):
    assert client.get("/command").status_code == 302
    assert client.get("/api/state").status_code == 401


def test_login_and_logout(client):
    tok, r = login(client)
    assert r.status_code == 302 and client.get("/api/state").status_code == 200
    assert post(client, "/logout", tok).status_code == 302
    assert client.get("/api/state").status_code == 401


def test_wrong_password_then_lockout(client):
    for _ in range(5):
        login(client, "opr", "wrong-password-x")
    _, r = login(client, "opr", "correct-horse-1")       # right password, but locked
    assert b"Too many" in r.data and client.get("/api/state").status_code == 401


def test_csrf_is_required_for_changes(client, app):
    login(client, "opr")
    r = client.post("/api/copilot/ask", json={"text": "hi"})
    assert r.status_code == 403 and r.json["error"] == "csrf"


def test_roles(client):
    tok, _ = login(client, "opr")
    assert client.get("/api/devices").status_code == 403
    assert client.get("/devices").status_code == 302
    tok, _ = login(client, "col", )
    assert client.get("/api/state").status_code == 403
    assert client.get("/api/collector").status_code == 200


def test_open_redirect_is_blocked(client):
    r = client.get("/login")
    tok = r.get_data(as_text=True).split('name="csrf_token" value="')[1].split('"')[0]
    r = client.post("/login?next=//evil.example", data={"username": "adm", "password": "correct-horse-1", "csrf_token": tok})
    assert "evil.example" not in r.headers["Location"]


def test_collector_only_touches_own_company(client, app):
    signed(client, app, "ESP-1", {"bin": "B-001", "fill": [90, 1, 1, 1]})        # North -> CO-1
    signed(client, app, "ESP-2", {"bin": "B-002", "fill": [90]})                 # South -> CO-2
    c = db_of(app)
    mine = c.execute("SELECT id FROM alerts WHERE bin_id='B-001'").fetchone()["id"]
    theirs = c.execute("SELECT id FROM alerts WHERE bin_id='B-002'").fetchone()["id"]
    c.close()
    tok, _ = login(client, "col")
    feed = client.get("/api/collector").json["alerts"]
    assert [a["bin"] for a in feed] == ["B-001"]
    assert post(client, f"/api/alerts/{theirs}/state", tok, json={"state": "emptied"}).status_code == 403
    assert post(client, f"/api/alerts/{mine}/state", tok, json={"state": "on_the_way"}).status_code == 200
    assert post(client, f"/api/alerts/{mine}/state", tok, json={"state": "emptied"}).status_code == 200


def test_illegal_transition(client, app):
    signed(client, app, "ESP-1", {"bin": "B-001", "fill": [90, 1, 1, 1]})
    tok, _ = login(client, "opr")
    c = db_of(app); aid = c.execute("SELECT id FROM alerts").fetchone()["id"]; c.close()
    assert post(client, f"/api/alerts/{aid}/state", tok, json={"state": "emptied"}).status_code == 200
    assert post(client, f"/api/alerts/{aid}/state", tok, json={"state": "on_the_way"}).status_code == 409


def test_audit_chain_detects_tampering(app):
    c = db_of(app)
    for i in range(4):
        audit.log(c, "x", "act", "t", f"detail {i}")
    assert audit.verify(c)["ok"]
    c.execute("UPDATE audit SET detail='edited' WHERE id=2")
    r = audit.verify(c)
    assert not r["ok"] and r["broken_at"] == 2
    c.close()


def test_audit_chain_detects_deleted_entry(app):
    c = db_of(app)
    for i in range(4):
        audit.log(c, "x", "act", "t", str(i))
    c.execute("DELETE FROM audit WHERE id=2")
    assert not audit.verify(c)["ok"]
    c.close()


def test_device_secrets_are_encrypted_at_rest(app):
    c = db_of(app)
    raw = c.execute("SELECT secret_enc FROM devices WHERE id='ESP-1'").fetchone()["secret_enc"]
    c.close()
    assert app.secrets["ESP-1"].encode() not in raw


def test_security_headers_and_ops_endpoints(client):
    r = client.get("/login")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"] and r.headers["X-Frame-Options"] == "DENY"
    assert client.get("/healthz").json == {"status": "ok"} and client.get("/readyz").status_code == 200
    m = client.get("/metrics").get_data(as_text=True)
    assert 'citybin_bins{status="offline"} 2' in m


def test_metrics_token(app):
    app.config["METRICS_TOKEN"] = "s3cret"
    c = app.test_client()
    assert c.get("/metrics").status_code == 401
    assert c.get("/metrics", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_revoke_via_api(client, app):
    tok, _ = login(client, "adm")
    assert post(client, "/api/devices/ESP-1/revoke", tok).status_code == 200
    assert signed(client, app, "ESP-1", {"bin": "B-001", "fill": [1, 1, 1, 1]}).status_code == 401
    assert client.get("/api/audit/verify").json["ok"] is True
