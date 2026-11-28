"""Read-side helpers: bin status, compartments and fill-rate forecasting."""
import json

COMP_LABELS = {
    "plastic": "Plastic", "glass": "Glass", "paper_carton": "Paper and carton", "other": "Other",
    "general": "General waste",
}
STREAM_COLORS = {"plastic": "#F1B60A", "glass": "#1E9C56", "paper_carton": "#2D6DD4",
                 "other": "#7B8681", "general": "#7B8681"}


def comp_names(bin_row) -> list[str]:
    return [c for c in (bin_row["comp_names"] or "").split(",") if c]


def comp_label(name: str) -> str:
    return COMP_LABELS.get(name, name.replace("_", " ").capitalize())


def parse_fills(raw) -> list[int]:
    try:
        v = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    return [int(x) for x in v if isinstance(x, (int, float))]


def worst(fills: list[int]) -> tuple[int, int]:
    """(index, value) of the fullest valid compartment, or (0, -1) if none are valid."""
    best_i, best_v = 0, -1
    for i, v in enumerate(fills):
        if v >= 0 and v > best_v:
            best_i, best_v = i, v
    return best_i, best_v


def is_offline(bin_row, cfg, now: int) -> bool:
    return bin_row["last_seen"] is None or now - bin_row["last_seen"] > cfg["OFFLINE_AFTER_S"]


def status_of(bin_row, cfg, now: int) -> str:
    """offline | urgent | warn | ok"""
    if is_offline(bin_row, cfg, now):
        return "offline"
    _, w = worst(parse_fills(bin_row["last_fill"]))
    if w >= cfg["URGENT_PCT"]:
        return "urgent"
    if w >= cfg["WARN_PCT"]:
        return "warn"
    return "ok"


def _slope_per_hour(points: list[tuple[float, float]]) -> float | None:
    """Least-squares slope of fill (percent) against time (hours). None if not enough data."""
    n = len(points)
    if n < 3:
        return None
    t0 = points[0][0]
    xs = [p[0] - t0 for p in points]
    ys = [p[1] for p in points]
    if xs[-1] < 10 / 60:        # need at least 10 minutes of history
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / den


def forecast(db, bin_row, cfg, now: int, window_h: float = 6.0) -> dict:
    """Per compartment fill rate (percent per hour) and hours until the urgent level.

    Only readings since the last emptying are used: a sharp drop restarts the history.
    """
    fills_now = parse_fills(bin_row["last_fill"])
    since = now - int(window_h * 3600)
    rows = db.execute("SELECT ts, fills FROM readings WHERE bin_id=? AND ts>=? ORDER BY ts",
                      (bin_row["id"], since)).fetchall()
    series = [(r["ts"] / 3600.0, parse_fills(r["fills"])) for r in rows]
    out = {"rates": [], "eta_h": [], "best_eta_h": None, "best_comp": None}
    for i in range(len(fills_now)):
        pts, prev = [], None
        for t, f in series:
            if i >= len(f) or f[i] < 0:
                continue
            if prev is not None and f[i] < prev - 15:      # emptied: forget what came before
                pts = []
            pts.append((t, float(f[i])))
            prev = f[i]
        rate = _slope_per_hour(pts)
        out["rates"].append(None if rate is None else round(rate, 2))
        cur = fills_now[i]
        if rate is None or rate < 0.5 or cur < 0:
            out["eta_h"].append(None)
        elif cur >= cfg["URGENT_PCT"]:
            out["eta_h"].append(0.0)
        else:
            out["eta_h"].append(round((cfg["URGENT_PCT"] - cur) / rate, 2))
    etas = [(e, i) for i, e in enumerate(out["eta_h"]) if e is not None]
    if etas:
        out["best_eta_h"], out["best_comp"] = min(etas)
    return out


def eta_text(eta_h: float | None) -> str:
    if eta_h is None:
        return "No fast filling seen"
    if eta_h <= 0:
        return "Full now"
    if eta_h < 1:
        return f"Full in about {max(int(round(eta_h * 60 / 5)) * 5, 5)} minutes"
    return f"Full in about {round(eta_h)} hour" + ("" if round(eta_h) == 1 else "s")


def company_for_zone(db, zone: str):
    for c in db.execute("SELECT * FROM companies ORDER BY id"):
        if zone in [z.strip() for z in (c["zones"] or "").split(",")]:
            return c
    return db.execute("SELECT * FROM companies ORDER BY id LIMIT 1").fetchone()
