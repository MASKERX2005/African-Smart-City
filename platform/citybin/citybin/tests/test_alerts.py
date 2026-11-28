from citybin import alerts, copilot, fleet
from citybin.db import now

from .conftest import db_of, signed


def send(client, app, vals, dev="ESP-1", bid="B-001"):
    r = signed(client, app, dev, {"bin": bid, "fill": vals})
    assert r.status_code == 200
    return r


def open_alerts(app):
    c = db_of(app)
    try:
        return [dict(r) for r in c.execute("SELECT * FROM alerts ORDER BY id")]
    finally:
        c.close()


def outbox(app):
    c = db_of(app)
    try:
        return [dict(r) for r in c.execute("SELECT * FROM outbox ORDER BY id")]
    finally:
        c.close()


def test_below_warning_opens_nothing(client, app):
    send(client, app, [50, 20, 79, 10])
    assert open_alerts(app) == []


def test_warning_opens_alert_and_emails_the_company_of_the_zone(client, app):
    send(client, app, [50, 20, 82, 10])
    a = open_alerts(app)
    assert len(a) == 1 and a[0]["level"] == "warn" and a[0]["state"] == "notified" and a[0]["comp"] == 2
    mails = outbox(app)
    assert [m["channel"] for m in mails] == ["email"] and mails[0]["to_addr"] == "clean@x.example"
    assert "paper and carton compartment" in mails[0]["body"]


def test_same_bin_does_not_spam(client, app):
    for v in (82, 84, 86):
        send(client, app, [10, 10, v, 10])
    assert len(open_alerts(app)) == 1 and len(outbox(app)) == 1


def test_urgent_adds_sms_and_upgrades_the_same_alert(client, app):
    send(client, app, [10, 10, 85, 10])
    send(client, app, [10, 10, 96, 10])
    a = open_alerts(app)
    assert len(a) == 1 and a[0]["level"] == "urgent"
    assert sorted(m["channel"] for m in outbox(app)) == ["email", "email", "sms"]


def test_alert_closes_by_itself_when_bin_is_emptied(client, app):
    send(client, app, [10, 10, 90, 10])
    send(client, app, [5, 5, 8, 5])
    assert open_alerts(app)[0]["state"] == "emptied"


def test_sensor_fault_does_not_open_alert(client, app):
    send(client, app, [-1, -1, -1, -1])
    assert open_alerts(app) == []


def test_single_compartment_bin_from_arduino_style_gateway(client, app):
    send(client, app, [88], dev="ESP-2", bid="B-002")
    a = open_alerts(app)
    assert a[0]["bin_id"] == "B-002" and outbox(app)[0]["to_addr"] == "other@x.example"


def test_escalation_after_no_answer(app):
    c = db_of(app)
    c.execute("INSERT INTO alerts(bin_id,comp,level,state,fill,opened_at,notified_at,company_id) "
              "VALUES ('B-001',0,'warn','notified',85,?,?, 'CO-1')", (now() - 4000, now() - 4000))
    n = alerts.run_escalations(c, app.config)
    assert n == 1
    assert alerts.run_escalations(c, app.config) == 0     # only once
    to = [r["to_addr"] for r in c.execute("SELECT to_addr FROM outbox")]
    assert "supervisor@city.example" in to
    c.close()


def test_forecast_needs_history_and_restarts_after_emptying(app):
    c = db_of(app)
    t = now()
    for i in range(7):   # +10 points every 10 minutes = 60 per hour
        c.execute("INSERT INTO readings(bin_id,ts,fills) VALUES ('B-002',?,?)", (t - (6 - i) * 600, f"[{20 + i * 10}]"))
    c.execute("UPDATE bins SET last_fill='[80]', last_seen=? WHERE id='B-002'", (t,))
    b = c.execute("SELECT * FROM bins WHERE id='B-002'").fetchone()
    fc = fleet.forecast(c, b, app.config, t)
    assert 50 < fc["rates"][0] < 70 and fc["best_eta_h"] is not None and fc["best_eta_h"] < 0.5
    c.close()


def test_copilot_plan_changes_nothing_until_approved(client, app):
    send(client, app, [10, 10, 90, 10])          # alert exists, company already told
    c = db_of(app)
    c.execute("UPDATE bins SET last_fill='[91]', last_seen=? WHERE id='B-002'", (now(),))
    before = c.execute("SELECT COUNT(*) c FROM outbox").fetchone()["c"]
    plans = copilot.make_plans(c, app.config, "tester")
    assert plans and c.execute("SELECT COUNT(*) c FROM outbox").fetchone()["c"] == before
    assert c.execute("SELECT COUNT(*) c FROM alerts WHERE bin_id='B-002'").fetchone()["c"] == 0
    pid = [p for p in plans if "B-002" in p["bins"]][0]["id"]
    ok, _ = copilot.approve(c, app.config, pid, "tester")
    assert ok
    al = c.execute("SELECT * FROM alerts WHERE bin_id='B-002'").fetchone()
    assert al["state"] == "on_the_way" and al["truck_id"] == "T-2"
    assert copilot.approve(c, app.config, pid, "tester")[0] is False     # cannot approve twice
    c.close()


def test_second_plan_request_does_not_duplicate_bins(client, app):
    c = db_of(app)
    c.execute("UPDATE bins SET last_fill='[91]', last_seen=? WHERE id='B-002'", (now(),))
    assert copilot.make_plans(c, app.config, "t")
    assert copilot.make_plans(c, app.config, "t") == []
    c.close()
