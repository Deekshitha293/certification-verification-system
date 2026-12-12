"""Certificate Verification System: find fake online-course certificates."""

from __future__ import annotations

import logging
import os

from flask import Flask
from flask_wtf.csrf import CSRFProtect

from .config import Config
from .db import Database
from .jobs import JobRunner
from .net import Fetcher

csrf = CSRFProtect()


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not os.environ.get("SECRET_KEY") and not app.testing:
        app.logger.warning("SECRET_KEY is not set: sessions reset on every restart. Set it in production.")

    db = Database(app.config["DATABASE_PATH"])
    db.mark_interrupted()
    removed = db.purge_older_than(app.config["RETENTION_DAYS"])
    if removed:
        app.logger.info("removed %d batches older than %d days", removed, app.config["RETENTION_DAYS"])

    fetcher = Fetcher(timeout=app.config["HTTP_TIMEOUT"], enabled=app.config["ENABLE_ONLINE_CHECKS"])
    app.extensions["db"] = db
    app.extensions["fetcher"] = fetcher
    app.extensions["runner"] = JobRunner(db, fetcher, app.config["WORKER_THREADS"],
                                         inline=app.config["RUN_JOBS_INLINE"])

    csrf.init_app(app)
    from .web import bp

    app.register_blueprint(bp)
    return app
