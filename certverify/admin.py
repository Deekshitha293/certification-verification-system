"""Administrator screens: first-run wizard, institution settings, privacy,
backup / restore and demo data."""

from __future__ import annotations

from typing import Any

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from . import backup as B
from . import demo
from . import settings as S
from .auth import admin_required, audit
from .db import Database

bp = Blueprint("admin", __name__)


def db() -> Database:
    return current_app.extensions["db"]


def _data_dir() -> str:
    return current_app.config["DATA_DIR"]


def _save_settings_form() -> bool:
    """Shared by the wizard and the settings page. Returns False on a problem."""
    form = request.form
    values = {
        "institution_name": form.get("institution_name", "").strip()[:200] or S.DEFAULTS["institution_name"],
        "institution_address": form.get("institution_address", "").strip()[:200],
        "department": form.get("department", "").strip()[:200],
        "academic_year": form.get("academic_year", "").strip()[:100],
    }
    retention = form.get("retention", "90")
    if retention not in S.RETENTION_CHOICES:
        flash("Choose how long uploaded certificates are kept.", "error")
        return False
    values["retention"] = retention
    logo = request.files.get("logo")
    if logo and logo.filename:
        try:
            S.save_logo(_data_dir(), logo.read())
            values["has_logo"] = "1"
        except S.LogoError as exc:
            flash(str(exc), "error")
            return False
    elif form.get("remove_logo"):
        S.remove_logo(_data_dir())
        values["has_logo"] = ""
    db().set_settings(values)
    audit("settings_changed", ", ".join(f"{k}={v}" for k, v in values.items() if k != "has_logo"))
    return True


@bp.route("/welcome", methods=["GET", "POST"])
@admin_required
def welcome() -> Any:
    """First-run wizard, steps 2-7 (step 1, the admin account, is /setup)."""
    if request.method == "POST" and _save_settings_form():
        db().set_settings({"setup_complete": "1"})
        flash("All set. Everything here can be changed later under Settings.", "message")
        return redirect(url_for("main.index"))
    return render_template("welcome.html", choices=S.RETENTION_CHOICES)


@bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings_page() -> Any:
    if request.method == "POST" and _save_settings_form():
        removed = current_app.extensions["jobs"].retention_tick()
        flash("Settings saved." + (f" Uploaded files of {removed} batch(es) were deleted under the new "
                                   "retention rule." if removed else ""), "message")
        return redirect(url_for("admin.settings_page"))
    return render_template("settings.html", choices=S.RETENTION_CHOICES)


@bp.route("/branding/logo.png")
def logo() -> Any:
    data = S.read_logo(_data_dir())
    if data is None:
        abort(404)
    return Response(data, mimetype="image/png", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ backup / restore

@bp.route("/backup")
@admin_required
def backup_page() -> Any:
    return render_template("backup.html", supported=B.supported(db()), data_dir=_data_dir())


@bp.route("/backup/create", methods=["POST"])
@admin_required
def backup_create() -> Any:
    include = bool(request.form.get("include_files"))
    try:
        data = B.create_backup(db(), _data_dir(), current_app.config["STORAGE_DIR"], include_files=include)
    except B.BackupError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.backup_page"))
    audit("backup_created", f"{len(data)} bytes, uploads={'yes' if include else 'no'}")
    return Response(data, mimetype="application/zip", headers={
        "Content-Disposition": f"attachment; filename={B.backup_filename()}", "Cache-Control": "no-store"})


@bp.route("/backup/restore", methods=["POST"])
@admin_required
def backup_restore() -> Any:
    upload = request.files.get("backup")
    if not upload or not upload.filename:
        flash("Choose the backup ZIP file first.", "error")
        return redirect(url_for("admin.backup_page"))
    if not request.form.get("confirm"):
        flash("Tick the box to confirm that the current data will be replaced.", "error")
        return redirect(url_for("admin.backup_page"))
    if db().running_jobs():
        flash("Wait until all batches have finished processing, then restore.", "error")
        return redirect(url_for("admin.backup_page"))
    data = upload.read()
    try:
        info = B.inspect_backup(data)
        audit("backup_restore_started", f"backup of {info['created_at']}")
        result = B.restore_backup(db(), _data_dir(), current_app.extensions["storage"], data)
    except B.BackupError as exc:
        flash(f"Nothing was changed. {exc}", "error")
        return redirect(url_for("admin.backup_page"))
    db().audit(None, "backup_restored", f"backup of {result['created_at']}; safety copy {result['safety_backup']}")
    session.clear()
    flash(f"Backup from {result['created_at'][:16].replace('T', ' ')} UTC restored. A copy of the previous data "
          f"was saved as {result['safety_backup']}. Please sign in again.", "message")
    return redirect(url_for("auth.login"))


# ------------------------------------------------------------------ demo data

@bp.route("/demo/load", methods=["POST"])
@admin_required
def demo_load() -> Any:
    if not current_app.config.get("ENABLE_DEMO"):
        abort(404)
    service = current_app.extensions["jobs"]
    job_id = service.submit(g.user["id"], "sheet", demo.DEMO_TITLE, demo.submissions(),
                            ["DEMO DATA: synthetic students and certificates. Nothing here is real; "
                             "no website is contacted.", "Delete it any time with 'Delete all demo data'."],
                            class_section=demo.DEMO_CLASS, is_demo=True)
    audit("demo_loaded", job_id)
    flash("Demo batch created with synthetic certificates. It takes a few seconds to check.", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/demo/delete", methods=["POST"])
@admin_required
def demo_delete() -> Any:
    service = current_app.extensions["jobs"]
    ids = db().demo_job_ids()
    busy = 0
    for job_id in ids:
        job = db().get_job(job_id)
        if job and job["status"] == "running":
            busy += 1
            continue
        service.delete(job_id)
    audit("demo_deleted", f"{len(ids) - busy} batch(es)")
    flash(f"Deleted {len(ids) - busy} demo batch(es)." + (" Some are still being checked; try again in a moment."
                                                          if busy else ""), "message")
    return redirect(url_for("main.index"))
