#!/usr/bin/env python3
"""Admin commands.   python manage.py <command> --help

    init                      create the database
    add-user NAME ROLE        admin | operator | collector  (asks for the password)
    add-device ID ROLE        bin | gateway; prints the secret ONCE
    seed-demo                 sample city (clearly fake data) + demo accounts + demo device keys
    verify-audit              check the hash chain
    backup FILE / restore FILE   encrypted database copy
"""
import argparse
import getpass
import json
import os
import secrets
import sqlite3
import sys
import tempfile
from pathlib import Path

from werkzeug.security import generate_password_hash

from citybin import audit, create_app
from citybin.crypto import fingerprint
from citybin.db import get_db, now

DEMO_PASSWORD = "citybin-demo"  # nosec B105      # demo accounts only. Never use outside the hackathon.

COMPANIES = [
    ("CO-1", "Propre Ville SARL", "dispatch@propre-ville.example", "+212600000001", "North,Center"),
    ("CO-2", "GreenCollect", "ops@greencollect.example", "+212600000002", "South,Harbor"),
]
TRUCKS = [("T-01", "Truck 1", "CO-1"), ("T-02", "Truck 2", "CO-1"), ("T-03", "Truck 3", "CO-2")]
# id, place, zone, x, y, comps, hardware
BINS = [
    ("B-001", "Place Hassan II", "Center", 46, 40, "plastic,glass,paper_carton,other", "esp32"),
    ("B-002", "Avenue Mohammed V", "Center", 52, 47, "plastic,glass,paper_carton,other", "esp32"),
    ("B-003", "Central market", "Center", 40, 52, "plastic,glass,paper_carton,other", "esp32"),
    ("B-004", "Railway station", "North", 28, 22, "plastic,glass,paper_carton,other", "esp32"),
    ("B-005", "Public garden", "North", 18, 34, "general", "uno"),
    ("B-006", "City hospital", "North", 36, 14, "plastic,glass,paper_carton,other", "esp32"),
    ("B-007", "University gate", "North", 64, 20, "general", "uno"),
    ("B-008", "Sports hall", "North", 78, 30, "plastic,paper_carton", "uno"),
    ("B-009", "Old harbor", "Harbor", 80, 62, "plastic,glass,paper_carton,other", "esp32"),
    ("B-010", "Fish market", "Harbor", 70, 72, "general", "uno"),
    ("B-011", "Beach promenade", "Harbor", 88, 78, "plastic,glass,paper_carton,other", "esp32"),
    ("B-012", "South bus stop", "South", 34, 74, "general", "uno"),
    ("B-013", "Primary school", "South", 22, 66, "plastic,paper_carton", "uno"),
    ("B-014", "Housing block 7", "South", 48, 84, "plastic,glass,paper_carton,other", "esp32"),
]

# bin -> fill per compartment at the moment of seeding, so the demo has something to show immediately
START = {
    "B-001": [91, 55, 62, 30], "B-002": [97, 40, 71, 22], "B-003": [60, 35, 83, 48], "B-004": [45, 88, 30, 20],
    "B-005": [84], "B-006": [30, 25, 40, 66], "B-007": [52], "B-008": [86, 40], "B-009": [38, 22, 61, 70],
    "B-010": [96], "B-011": [20, 18, 25, 32], "B-012": [41], "B-013": [33, 76], "B-014": [74, 58, 90, 27],
}
RATE = {"plastic": 6.0, "glass": 2.5, "paper_carton": 4.0, "other": 3.0, "general": 5.0}   # percent per hour (demo)




def app_ctx():
    app = create_app({"RUN_BACKGROUND": False})
    return app, app.app_context()


def add_device(db, app, dev_id, role, hw=""):
    secret = secrets.token_hex(32)
    db.execute("INSERT INTO devices(id,role,secret_enc,fingerprint,hw,created_at) VALUES (?,?,?,?,?,?)",
               (dev_id, role, app.extensions["secretbox"].seal(secret.encode()), fingerprint(secret), hw, now()))
    audit.log(db, "admin-cli", "device_added", dev_id, f"{role} {hw}".strip())
    return secret


def cmd_init(_a):
    app, ctx = app_ctx()
    with ctx:
        get_db()
    print("database ready:", app.config["DATABASE"])


def cmd_add_user(a):
    app, ctx = app_ctx()
    pw = getpass.getpass("Password (min 10 chars): ") if not a.password else a.password
    if len(pw) < 10:
        sys.exit("password too short")
    with ctx:
        db = get_db()
        db.execute("INSERT INTO users(username,password_hash,role,truck_id,created_at) VALUES (?,?,?,?,?)",
                   (a.name, generate_password_hash(pw), a.role, a.truck, now()))
        audit.log(db, "admin-cli", "user_added", a.name, a.role)
    print("user created")


def cmd_add_device(a):
    app, ctx = app_ctx()
    with ctx:
        secret = add_device(get_db(), app, a.id, a.role, a.hw)
    print(f"device {a.id} registered.\nSECRET (shown once, put it in the device): {secret}")


def _backfill(db):
    """24 hours of invented history (a reading every 15 minutes) so charts and forecasts have data.
    Each compartment fills at its own rate and drops back near zero when "emptied"."""
    import random
    rnd = random.Random(7)      # fixed seed: the demo looks the same every time
    t_end = now()
    for bid, _p, _z, _x, _y, comps, _hw in BINS:
        names = comps.split(",")
        for step in range(96, -1, -1):
            hours_ago = step * 0.25
            fills = []
            for i, n in enumerate(names):
                final = START[bid][i]
                v = final - RATE.get(n, 4.0) * hours_ago + rnd.uniform(-1.5, 1.5)
                while v < 3:
                    v += 90          # went below zero going back in time = it was emptied in between
                fills.append(max(0, min(100, round(v))))
            if step == 0:
                fills = list(START[bid])
            db.execute("INSERT INTO readings(bin_id,ts,fills) VALUES (?,?,?)",
                       (bid, t_end - step * 900, json.dumps(fills)))
        db.execute("UPDATE bins SET last_fill=?, last_seen=? WHERE id=?", (json.dumps(START[bid]), t_end, bid))


def cmd_seed_demo(_a):
    app, ctx = app_ctx()
    keys = {}
    with ctx:
        db = get_db()
        if db.execute("SELECT COUNT(*) c FROM bins").fetchone()["c"]:
            sys.exit("database already has bins; delete data/citybin.db to reseed")
        for c in COMPANIES:
            db.execute("INSERT INTO companies VALUES (?,?,?,?,?)", c)
        for t in TRUCKS:
            db.execute("INSERT INTO trucks VALUES (?,?,?)", t)
        for name, role, truck in (("admin", "admin", None), ("operator", "operator", None),
                                  ("collector", "collector", "T-01")):
            db.execute("INSERT INTO users(username,password_hash,role,truck_id,created_at) VALUES (?,?,?,?,?)",
                       (name, generate_password_hash(DEMO_PASSWORD), role, truck, now()))
        # ESP32 bins talk directly; Arduino Uno R3 bins go through one gateway per zone.
        for gw, _zone in (("GW-NORTH", "North"), ("GW-HARBOR", "Harbor"), ("GW-SOUTH", "South")):
            keys[gw] = add_device(db, app, gw, "gateway", "esp32 gateway for Arduino Uno bins")
        for bid, place, zone, x, y, comps, hw in BINS:
            if hw == "esp32":
                dev = bid.replace("B-", "ESP-")
                keys[dev] = add_device(db, app, dev, "bin", "esp32")
            else:
                dev = {"North": "GW-NORTH", "Harbor": "GW-HARBOR", "South": "GW-SOUTH"}[zone]
            db.execute("INSERT INTO bins(id,place,zone,map_x,map_y,device_id,comp_names,created_at) VALUES (?,?,?,?,?,?,?,?)",
                       (bid, place, zone, x, y, dev, comps, now()))
        _backfill(db)
        audit.log(db, "admin-cli", "demo_seeded", "", f"{len(BINS)} bins")
    path = Path(app.config["DATABASE"]).parent / "demo_devices.json"
    path.write_text(json.dumps({"bins": {b[0]: None for b in BINS}, "keys": keys,
                                "owners": {b[0]: (b[0].replace("B-", "ESP-") if b[6] == "esp32" else
                                                  {"North": "GW-NORTH", "Harbor": "GW-HARBOR", "South": "GW-SOUTH"}[b[2]])
                                           for b in BINS}}, indent=1))
    os.chmod(path, 0o600)
    print(f"demo city created ({len(BINS)} bins). Accounts: admin / operator / collector, password: {DEMO_PASSWORD}")
    print("device keys for the simulator saved to", path, "(chmod 600)")


def cmd_verify(_a):
    _, ctx = app_ctx()
    with ctx:
        r = audit.verify(get_db())
    print(r)
    sys.exit(0 if r["ok"] else 1)


def cmd_backup(a):
    app, ctx = app_ctx()
    with ctx:
        src = sqlite3.connect(app.config["DATABASE"])
        fd, tmp = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        dst = sqlite3.connect(tmp)
        src.backup(dst)
        dst.close()
        src.close()
        data = Path(tmp).read_bytes()
        os.unlink(tmp)
        Path(a.file).write_bytes(app.extensions["secretbox"].seal(data))
    print("encrypted backup written:", a.file)


def cmd_restore(a):
    app, _ = app_ctx()
    data = app.extensions["secretbox"].open(Path(a.file).read_bytes())
    Path(app.config["DATABASE"]).write_bytes(data)
    print("restored into", app.config["DATABASE"])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    s = sub.add_parser("add-user")
    s.add_argument("name"); s.add_argument("role", choices=["admin", "operator", "collector"])
    s.add_argument("--truck"); s.add_argument("--password", help="avoid: visible in shell history")
    s.set_defaults(fn=cmd_add_user)
    s = sub.add_parser("add-device")
    s.add_argument("id"); s.add_argument("role", choices=["bin", "gateway"]); s.add_argument("--hw", default="")
    s.set_defaults(fn=cmd_add_device)
    sub.add_parser("seed-demo").set_defaults(fn=cmd_seed_demo)
    sub.add_parser("verify-audit").set_defaults(fn=cmd_verify)
    for n, f in (("backup", cmd_backup), ("restore", cmd_restore)):
        s = sub.add_parser(n); s.add_argument("file"); s.set_defaults(fn=f)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
