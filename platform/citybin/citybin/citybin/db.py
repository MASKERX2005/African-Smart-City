"""SQLite layer: schema, connection helpers. Parameterised queries only."""
import sqlite3
import time

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    username TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','operator','collector')),
    truck_id TEXT,
    created_at INTEGER NOT NULL,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS companies(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
    zones TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS trucks(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, company_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices(
    id TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK(role IN ('bin','gateway')),
    secret_enc BLOB NOT NULL,
    fingerprint TEXT NOT NULL,
    hw TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    last_seen INTEGER,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bins(
    id TEXT PRIMARY KEY,
    place TEXT NOT NULL,
    zone TEXT NOT NULL,
    map_x REAL NOT NULL DEFAULT 50,
    map_y REAL NOT NULL DEFAULT 50,
    device_id TEXT,
    comp_names TEXT NOT NULL DEFAULT 'plastic,glass,paper_carton,other',
    last_fill TEXT,
    last_seen INTEGER,
    locked INTEGER NOT NULL DEFAULT 0,
    rssi INTEGER,
    fw TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS readings(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bin_id TEXT NOT NULL, ts INTEGER NOT NULL, fills TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readings_bin_ts ON readings(bin_id, ts);
CREATE TABLE IF NOT EXISTS alerts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bin_id TEXT NOT NULL,
    comp INTEGER NOT NULL DEFAULT 0,
    level TEXT NOT NULL CHECK(level IN ('warn','urgent')),
    state TEXT NOT NULL CHECK(state IN ('detected','notified','on_the_way','emptied')),
    fill INTEGER NOT NULL,
    opened_at INTEGER NOT NULL,
    notified_at INTEGER,
    ack_at INTEGER,
    closed_at INTEGER,
    truck_id TEXT,
    company_id TEXT,
    escalated INTEGER NOT NULL DEFAULT 0,
    predicted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_alerts_bin ON alerts(bin_id, state);
CREATE TABLE IF NOT EXISTS outbox(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    channel TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    alert_id INTEGER,
    status TEXT NOT NULL DEFAULT 'queued'
);
CREATE TABLE IF NOT EXISTS plans(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    company_id TEXT,
    truck_id TEXT,
    bins TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected'))
);
CREATE TABLE IF NOT EXISTS audit(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nonces(
    device_id TEXT NOT NULL, nonce TEXT NOT NULL, ts INTEGER NOT NULL,
    PRIMARY KEY(device_id, nonce)
);
CREATE INDEX IF NOT EXISTS idx_nonces_ts ON nonces(ts);
CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, value INTEGER NOT NULL DEFAULT 0);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)  # autocommit; we use BEGIN explicitly
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db(path: str) -> None:
    conn = connect(path)
    conn.executescript(SCHEMA)
    conn.close()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def now() -> int:
    return int(time.time())


def bump(conn, name: str, n: int = 1) -> None:
    conn.execute(
        "INSERT INTO counters(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=value+?",
        (name, n, n),
    )


def counters(conn) -> dict:
    return {r["name"]: r["value"] for r in conn.execute("SELECT name, value FROM counters")}
