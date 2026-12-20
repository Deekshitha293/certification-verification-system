"""Application configuration, read from environment variables.

Everything defaults to a zero-cost, local-first setup: one folder (DATA_DIR)
holds the SQLite database, uploaded certificates, logs and the generated secret
key. Nothing needs a cloud account.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from datetime import timedelta
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader (KEY=VALUE lines), so no extra dependency is needed."""
    file = Path(path)
    if not file.is_file():
        return
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def persistent_secret(data_dir: Path) -> str:
    """Use SECRET_KEY if set; otherwise create one once and keep it in DATA_DIR,
    so logins survive restarts without any manual setup."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    data_dir.mkdir(parents=True, exist_ok=True)
    key_file = data_dir / "secret_key"
    if key_file.is_file():
        return key_file.read_text(encoding="utf-8").strip()
    key = secrets.token_hex(32)
    key_file.write_text(key, encoding="utf-8")
    with contextlib.suppress(OSError):  # Windows has no chmod
        key_file.chmod(0o600)
    return key


def build_config(overrides: dict | None = None) -> dict:
    overrides = overrides or {}
    data_dir = Path(overrides.get("DATA_DIR") or os.environ.get("DATA_DIR", "data")).resolve()
    cfg: dict = {
        "DATA_DIR": str(data_dir),
        # Storage locations (all local by default)
        "DATABASE_URL": os.environ.get("DATABASE_URL", f"sqlite:///{(data_dir / 'certverify.db').as_posix()}"),
        "STORAGE_BACKEND": os.environ.get("STORAGE_BACKEND", "local"),
        "STORAGE_DIR": os.environ.get("STORAGE_DIR", str(data_dir / "uploads")),
        "LOG_DIR": os.environ.get("LOG_DIR", str(data_dir / "logs")),
        "KEEP_UPLOADED_FILES": _bool("KEEP_UPLOADED_FILES", True),
        # Flask / sessions
        "MAX_CONTENT_LENGTH": _int("MAX_UPLOAD_MB", 100) * 1024 * 1024,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": _bool("SESSION_COOKIE_SECURE", False),
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=_int("SESSION_HOURS", 12)),
        "WTF_CSRF_TIME_LIMIT": None,
        "ENABLE_HSTS": _bool("ENABLE_HSTS", False),
        # Accounts
        "MIN_PASSWORD_LENGTH": _int("MIN_PASSWORD_LENGTH", 10),
        "MAX_FAILED_LOGINS": _int("MAX_FAILED_LOGINS", 5),
        "LOCKOUT_MINUTES": _int("LOCKOUT_MINUTES", 15),
        # Batch limits
        "MAX_FILES_PER_BATCH": _int("MAX_FILES_PER_BATCH", 500),
        "MAX_ROWS_PER_SHEET": _int("MAX_ROWS_PER_SHEET", 2000),
        "MAX_ZIP_UNCOMPRESSED_MB": _int("MAX_ZIP_UNCOMPRESSED_MB", 500),
        "MAX_SINGLE_FILE_MB": _int("MAX_SINGLE_FILE_MB", 20),
        # Processing
        "EMBEDDED_WORKER": _bool("EMBEDDED_WORKER", True),
        "WORKER_THREADS": _int("WORKER_THREADS", 4),
        "DB_POOL_SIZE": _int("DB_POOL_SIZE", 10),
        "HTTP_TIMEOUT": _int("HTTP_TIMEOUT", 15),
        "ENABLE_ONLINE_CHECKS": _bool("ENABLE_ONLINE_CHECKS", True),
        # Demo data (synthetic examples). Off in production; tests switch it on.
        "ENABLE_DEMO": _bool("ENABLE_DEMO", False),
        "TESTING": False,
    }
    cfg.update(overrides)
    if "SECRET_KEY" not in cfg:
        cfg["SECRET_KEY"] = persistent_secret(Path(cfg["DATA_DIR"]))
    return cfg
