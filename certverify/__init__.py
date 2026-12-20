"""Certificate Verification System: find fake online-course certificates.

Local-first: Flask + SQLite or self-hosted PostgreSQL + local file storage + local Tesseract OCR.
No cloud service, paid API or AI key is needed.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path

from flask import Flask
from flask_wtf.csrf import CSRFProtect

from .config import build_config
from .db import Database
from .jobs import JobService, Worker
from .net import Fetcher
from .storage import make_storage

csrf = CSRFProtect()
log = logging.getLogger(__name__)


def _setup_logging(log_dir: str, testing: bool) -> None:
    root = logging.getLogger()
    if getattr(root, "_certverify_configured", False):
        return
    level = os.environ.get("LOG_LEVEL", "INFO")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root.setLevel(level)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    if not testing:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        # Logs contain ids and counts only, never certificate contents.
        file_handler = logging.handlers.RotatingFileHandler(Path(log_dir) / "app.log", maxBytes=5_000_000,
                                                            backupCount=5, encoding="utf-8")
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    root._certverify_configured = True  # type: ignore[attr-defined]


def create_app(overrides: dict | None = None, start_worker: bool | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(build_config(overrides))
    _setup_logging(app.config["LOG_DIR"], app.config["TESTING"])

    db = Database(app.config["DATABASE_URL"], pool_size=app.config["DB_POOL_SIZE"])
    storage = make_storage(app.config["STORAGE_BACKEND"], app.config["STORAGE_DIR"])
    fetcher = Fetcher(timeout=app.config["HTTP_TIMEOUT"], enabled=app.config["ENABLE_ONLINE_CHECKS"])
    service = JobService(db, storage, fetcher, app.config["WORKER_THREADS"], app.config["KEEP_UPLOADED_FILES"])
    app.extensions.update(db=db, storage=storage, fetcher=fetcher, jobs=service)

    service.retention_tick()  # also runs hourly in the worker

    if db.count_users() == 0:
        from .auth import ensure_setup_token

        token = ensure_setup_token(app.config["DATA_DIR"])
        app.config["SETUP_TOKEN"] = token
        log.warning("No accounts yet. Create the first administrator at /setup?token=%s "
                    "(or run: python run.py create-admin)", token)

    csrf.init_app(app)
    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .web import bp as main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)

    @app.context_processor
    def inject_settings() -> dict:
        from flask import url_for

        from .settings import load

        site = load(db)
        emblem = url_for("admin.logo") if site.get("has_logo") else url_for("static", filename="bnmit-emblem.png")
        return {"site": site, "emblem": emblem}

    if start_worker is None:
        start_worker = app.config["EMBEDDED_WORKER"] and not app.config["TESTING"]
    if start_worker:
        worker = Worker(service)
        worker.start()
        app.extensions["worker"] = worker
    return app
