"""Append-only, hash-chained audit log."""
from . import crypto
from .db import now


def log(conn, actor: str, action: str, target: str = "", detail: str = "", result: str = "ok") -> int:
    """Append an entry. Uses BEGIN IMMEDIATE so two writers cannot fork the chain."""
    detail = detail[:300]
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else crypto.GENESIS
        ts = now()
        h = crypto.chain_hash(prev, ts, actor, action, target, detail, result)
        cur = conn.execute(
            "INSERT INTO audit(ts,actor,action,target,detail,result,prev_hash,hash) VALUES (?,?,?,?,?,?,?,?)",
            (ts, actor, action, target, detail, result, prev, h))
        conn.execute("COMMIT")
        return cur.lastrowid
    except Exception:
        conn.execute("ROLLBACK")
        raise


def verify(conn) -> dict:
    """Walk the chain from the start. Returns {ok, entries, broken_at}."""
    prev = crypto.GENESIS
    n = 0
    for r in conn.execute("SELECT * FROM audit ORDER BY id"):
        expect = crypto.chain_hash(prev, r["ts"], r["actor"], r["action"], r["target"], r["detail"], r["result"])
        if r["prev_hash"] != prev or r["hash"] != expect:
            return {"ok": False, "entries": n, "broken_at": r["id"]}
        prev = r["hash"]
        n += 1
    return {"ok": True, "entries": n, "broken_at": None}


def recent(conn, limit: int = 30, target: str | None = None):
    if target:
        rows = conn.execute("SELECT * FROM audit WHERE target=? ORDER BY id DESC LIMIT ?", (target, limit))
    else:
        rows = conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]
