"""CityBin Copilot configuration. Everything comes from environment variables (12-factor)."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def data_dir() -> Path:
    d = Path(os.environ.get("CITYBIN_DATA_DIR", BASE_DIR / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _persisted_secret(env_name: str, filename: str, nbytes: int = 32) -> str:
    """Env var if set, otherwise a random value stored once (chmod 600) in the data dir."""
    val = os.environ.get(env_name)
    if val:
        return val
    path = data_dir() / filename
    if path.exists():
        return path.read_text().strip()
    val = secrets.token_urlsafe(nbytes)
    path.write_text(val)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return val


def default_config() -> dict:
    d = data_dir()
    return {
        "SECRET_KEY": _persisted_secret("CITYBIN_SECRET_KEY", "session.key"),
        # Encrypts device secrets and backups at rest. LOSE IT = lose every device secret.
        "MASTER_KEY": _persisted_secret("CITYBIN_MASTER_KEY", "master.key"),
        "DATABASE": os.environ.get("CITYBIN_DB", str(d / "citybin.db")),
        "METRICS_TOKEN": os.environ.get("CITYBIN_METRICS_TOKEN", ""),
        # Alert rules
        "WARN_PCT": int(os.environ.get("CITYBIN_WARN_PCT", "80")),
        "URGENT_PCT": int(os.environ.get("CITYBIN_URGENT_PCT", "95")),
        "EMPTIED_BELOW_PCT": int(os.environ.get("CITYBIN_EMPTIED_BELOW_PCT", "25")),
        "ESCALATE_AFTER_S": int(os.environ.get("CITYBIN_ESCALATE_AFTER_S", "1800")),
        "OFFLINE_AFTER_S": int(os.environ.get("CITYBIN_OFFLINE_AFTER_S", "45")),
        "AUTO_NOTIFY": _bool("CITYBIN_AUTO_NOTIFY", "1"),
        "SUPERVISOR_EMAIL": os.environ.get("CITYBIN_SUPERVISOR_EMAIL", "supervisor@city.example"),
        # Optional outbound webhook (JSON, HMAC-signed with WEBHOOK_SECRET). Empty = outbox only.
        "WEBHOOK_URL": os.environ.get("CITYBIN_WEBHOOK_URL", ""),
        "WEBHOOK_SECRET": os.environ.get("CITYBIN_WEBHOOK_SECRET", ""),
        # Security
        "MAX_CLOCK_SKEW_S": int(os.environ.get("CITYBIN_MAX_SKEW", "300")),
        "SESSION_COOKIE_SECURE": _bool("CITYBIN_COOKIE_SECURE", "0"),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": 8 * 3600,
        "MAX_CONTENT_LENGTH": 64 * 1024,
        "RUN_BACKGROUND": _bool("CITYBIN_BACKGROUND", "1"),
        "LOG_JSON": _bool("CITYBIN_LOG_JSON", "0"),
    }
