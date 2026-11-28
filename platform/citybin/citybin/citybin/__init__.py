"""CityBin Copilot: city-wide control center for smart bins (hackathon prototype)."""
import json
import logging
import threading
import time

from flask import Flask

from . import alerts, config
from . import db as dbm
from .crypto import SecretBox
from .security import add_security_headers

__version__ = "1.0.0"


class _JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({"t": int(record.created), "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage()})


def _escalation_loop(app):
    while True:
        time.sleep(30)
        try:
            conn = dbm.connect(app.config["DATABASE"])
            try:
                alerts.run_escalations(conn, app.config)
            finally:
                conn.close()
        except Exception:   # noqa: BLE001 - background loop must survive
            app.logger.exception("escalation loop failed")


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    cfg = config.default_config() if not (overrides and "DATABASE" in overrides and "SECRET_KEY" in overrides
                                          and "MASTER_KEY" in overrides) else {}
    if not cfg:
        cfg = {k: v for k, v in _static_defaults().items()}
    cfg.update(overrides or {})
    app.config.update(cfg)
    if app.config["LOG_JSON"]:
        h = logging.StreamHandler()
        h.setFormatter(_JsonFormatter())
        logging.getLogger().handlers = [h]
        logging.getLogger().setLevel(logging.INFO)
    dbm.init_db(app.config["DATABASE"])
    app.extensions["secretbox"] = SecretBox(app.config["MASTER_KEY"])
    app.teardown_appcontext(dbm.close_db)
    app.after_request(add_security_headers)

    from .ingest import bp as ingest_bp
    from .views import api, ops, web
    for bp in (web, api, ops, ingest_bp):
        app.register_blueprint(bp)

    if app.config["RUN_BACKGROUND"]:
        threading.Thread(target=_escalation_loop, args=(app,), daemon=True).start()
    return app


def _static_defaults() -> dict:
    """Same keys as config.default_config() but without touching the disk (used by tests)."""
    return {
        "WARN_PCT": 80, "URGENT_PCT": 95, "EMPTIED_BELOW_PCT": 25, "ESCALATE_AFTER_S": 1800,
        "OFFLINE_AFTER_S": 45, "AUTO_NOTIFY": True, "SUPERVISOR_EMAIL": "supervisor@city.example",
        "WEBHOOK_URL": "", "WEBHOOK_SECRET": "", "METRICS_TOKEN": "", "MAX_CLOCK_SKEW_S": 300,  # nosec B105
        "SESSION_COOKIE_SECURE": False, "SESSION_COOKIE_HTTPONLY": True, "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": 8 * 3600, "MAX_CONTENT_LENGTH": 64 * 1024, "RUN_BACKGROUND": False,
        "LOG_JSON": False,
    }
