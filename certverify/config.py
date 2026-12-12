"""Application configuration, read from environment variables."""

from __future__ import annotations

import os
import secrets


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


class Config:
    # Flask
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    MAX_CONTENT_LENGTH = _int("MAX_UPLOAD_MB", 100) * 1024 * 1024
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    WTF_CSRF_TIME_LIMIT = None  # token valid for the session lifetime

    # Storage
    DATABASE_PATH = os.environ.get("DATABASE_PATH", os.path.join(os.getcwd(), "instance", "certverify.db"))
    RETENTION_DAYS = _int("RETENTION_DAYS", 30)

    # Access control: when set, the whole app is behind a shared password.
    ACCESS_PASSWORD = os.environ.get("ACCESS_PASSWORD", "")

    # Batch limits
    MAX_FILES_PER_BATCH = _int("MAX_FILES_PER_BATCH", 500)
    MAX_ROWS_PER_SHEET = _int("MAX_ROWS_PER_SHEET", 2000)
    MAX_ZIP_UNCOMPRESSED_MB = _int("MAX_ZIP_UNCOMPRESSED_MB", 500)
    MAX_SINGLE_FILE_MB = _int("MAX_SINGLE_FILE_MB", 20)

    # Processing
    WORKER_THREADS = _int("WORKER_THREADS", 6)
    HTTP_TIMEOUT = _int("HTTP_TIMEOUT", 15)
    ENABLE_ONLINE_CHECKS = _bool("ENABLE_ONLINE_CHECKS", True)
    RUN_JOBS_INLINE = _bool("RUN_JOBS_INLINE", False)  # tests: run synchronously

    # Security headers
    ENABLE_HSTS = _bool("ENABLE_HSTS", False)
