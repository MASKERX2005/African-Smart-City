#!/usr/bin/env python3
"""Pretends to be the whole fleet: signs and sends readings exactly like real bins would.

    python tools/fleet_simulator.py --url http://127.0.0.1:8000 --keys data/demo_devices.json
    add --speed 20 to make bins fill 20x faster, --once to send a single round and stop.
Uses only the standard library, so the same logic can be ported to the real firmware (see docs).
"""
import argparse
import hashlib
import hmac
import json
import random
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

STREAMS = {"plastic,glass,paper_carton,other": 4, "general": 1, "plastic,paper_carton": 2}
def sign(secret, device, ts, nonce, method, target, body):
    canon = "\n".join([device, str(ts), nonce, method, target, hashlib.sha256(body).hexdigest()])
    return hmac.new(secret.encode(), canon.encode(), hashlib.sha256).hexdigest()


def send(url, device, secret, payload, tamper=False):
    body = json.dumps(payload, separators=(",", ":")).encode()
    path = "/api/v1/ingest"
    ts, nonce = int(time.time()), secrets.token_hex(12)
    sig = sign(secret, device, ts, nonce, "POST", path, body)
    if tamper:
        body = body.replace(b"1", b"9", 1)
    req = urllib.request.Request(url + path, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Device-Id": device, "X-Timestamp": str(ts),
        "X-Nonce": nonce, "X-Signature": sig})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:  # nosec B310
            raw = r.read()
            want = hmac.new(secret.encode(), (nonce + "\n" + hashlib.sha256(raw).hexdigest()).encode(),
                            hashlib.sha256).hexdigest()
            ok = hmac.compare_digest(want, r.headers.get("X-Response-Signature", ""))
            return r.status, json.loads(raw), ok
    except urllib.error.HTTPError as e:
        return e.code, {}, False
    except urllib.error.URLError as e:
        print(f"cannot reach {url}: {e.reason} (will retry)")
        return 0, {}, False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--keys", default="data/demo_devices.json")
    ap.add_argument("--interval", type=float, default=5)
    ap.add_argument("--speed", type=float, default=1, help="time multiplier for filling")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--silent", nargs="*", default=[], help="bin ids that stop reporting (simulate a dead bin)")
    ap.add_argument("--attack", action="store_true", help="also send a forged and a wrong-key message (both must be refused)")
    a = ap.parse_args()
    cfg = json.loads(Path(a.keys).read_text())
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from manage import BINS, RATE, START  # same layout as the seed
    fills = {b: [float(x) for x in v] for b, v in START.items() if b in cfg["owners"]}
    comps = {b[0]: b[5].split(",") for b in BINS}
    last = time.time()
    while True:
        dt_h = (time.time() - last) / 3600 * a.speed
        last = time.time()
        by_dev = {}
        for bid, vals in fills.items():
            if bid in a.silent:
                continue
            for i, name in enumerate(comps[bid]):
                vals[i] = min(100.0, vals[i] + RATE.get(name, 4.0) * dt_h * random.uniform(0.6, 1.4))  # nosec B311
            locked = 1 if max(vals) >= 95 else 0
            by_dev.setdefault(cfg["owners"][bid], []).append(
                {"bin": bid, "fill": [round(v) for v in vals], "locked": locked,
                 "rssi": random.randint(-78, -48), "fw": "sim-1.0"})  # nosec B311
        for dev, readings in by_dev.items():
            code, resp, sig_ok = send(a.url, dev, cfg["keys"][dev], {"readings": readings})
            print(f"{dev:10s} -> {code} accepted={resp.get('accepted')} response_signature_ok={sig_ok}")
        if a.attack:
            dev = next(iter(by_dev))
            print("forged body        ->", send(a.url, dev, cfg["keys"][dev], {"readings": by_dev[dev]}, tamper=True)[0])
            print("wrong key          ->", send(a.url, dev, "0" * 64, {"readings": by_dev[dev]})[0])
        if a.once:
            return
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
