"""HTTP routes."""

from __future__ import annotations

import csv
import hmac
import io
import re
from typing import Any

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import RequestEntityTooLarge

from . import reports
from .batch import TEMPLATE_HEADERS, BatchError, collect_files, parse_sheet
from .extract import SUPPORTED_EXT, tesseract_available
from .models import FAKE, GENUINE, REVIEW, STATUS_LABELS, Submission

bp = Blueprint("main", __name__)

_JOB_ID = re.compile(r"^[0-9a-f]{32}$")


def db():
    return current_app.extensions["db"]


def runner():
    return current_app.extensions["runner"]


# ------------------------------------------------------------------ access control

@bp.before_app_request
def require_login() -> Any:
    password = current_app.config.get("ACCESS_PASSWORD")
    if not password or request.endpoint in ("main.login", "main.healthz", "static"):
        return None
    if not session.get("authenticated"):
        return redirect(url_for("main.login", next=request.full_path if request.method == "GET" else None))
    return None


@bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    if request.method == "POST":
        password = current_app.config.get("ACCESS_PASSWORD", "")
        given = request.form.get("password", "")
        if password and hmac.compare_digest(given.encode(), password.encode()):
            session.clear()
            session["authenticated"] = True
            session.permanent = True
            target = request.args.get("next") or ""
            return redirect(target if target.startswith("/") and not target.startswith("//") else url_for("main.index"))
        flash("Wrong password.", "error")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout() -> Any:
    session.clear()
    return redirect(url_for("main.login"))


@bp.after_app_request
def security_headers(resp: Response) -> Response:
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if current_app.config.get("ENABLE_HSTS"):
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


# ------------------------------------------------------------------ pages

@bp.route("/")
def index() -> Any:
    return render_template("index.html", ocr=tesseract_available(),
                           accept_files=",".join(sorted(SUPPORTED_EXT | {".zip"})))


@bp.route("/healthz")
def healthz() -> Any:
    return jsonify(status="ok", ocr=tesseract_available())


@bp.route("/history")
def history() -> Any:
    return render_template("history.html", jobs=db().recent_jobs(), labels=STATUS_LABELS,
                           GENUINE=GENUINE, FAKE=FAKE, REVIEW=REVIEW,
                           retention=current_app.config["RETENTION_DAYS"])


@bp.route("/template.csv")
def template_csv() -> Any:
    buf = io.StringIO()
    csv.writer(buf).writerow(TEMPLATE_HEADERS)
    return Response(buf.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=certificate-form-template.csv"})


def _limits() -> dict[str, int]:
    cfg = current_app.config
    return dict(max_files=cfg["MAX_FILES_PER_BATCH"],
                max_unzipped_bytes=cfg["MAX_ZIP_UNCOMPRESSED_MB"] * 1024 * 1024,
                max_file_bytes=cfg["MAX_SINGLE_FILE_MB"] * 1024 * 1024)


@bp.route("/check/single", methods=["POST"])
def check_single() -> Any:
    link = request.form.get("link", "").strip()[:2000]
    name = request.form.get("student_name", "").strip()[:200]
    upload = request.files.get("certificate")
    file_name, data = "", None
    if upload and upload.filename:
        file_name = upload.filename
        data = upload.read()
        ext = file_name.lower()[file_name.rfind("."):] if "." in file_name else ""
        if ext not in SUPPORTED_EXT:
            flash("Upload a PDF or an image (PNG/JPG) of the certificate.", "error")
            return redirect(url_for("main.index"))
        if len(data) > _limits()["max_file_bytes"]:
            flash("That file is too large.", "error")
            return redirect(url_for("main.index"))
    if not link and not data:
        flash("Paste the certificate's verification link or upload the certificate file.", "error")
        return redirect(url_for("main.index"))
    sub = Submission(source=file_name or "Single check", student_name=name, link=link,
                     file_name=file_name, file_bytes=data)
    title = f"Single check: {name or file_name or link[:60]}"
    job_id = runner().submit("single", title, [sub], [])
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/check/sheet", methods=["POST"])
def check_sheet() -> Any:
    upload = request.files.get("sheet")
    if not upload or not upload.filename:
        flash("Choose the responses file (.xlsx or .csv) first.", "error")
        return redirect(url_for("main.index", tab="batch"))
    try:
        subs, info = parse_sheet(upload.filename, upload.read(), current_app.config["MAX_ROWS_PER_SHEET"])
    except BatchError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.index", tab="batch"))
    job_id = runner().submit("sheet", f"Responses sheet: {upload.filename}", subs, info.describe())
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/check/files", methods=["POST"])
def check_files() -> Any:
    uploads = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
    if not uploads:
        flash("Choose the certificate files (PDF, images or a ZIP) first.", "error")
        return redirect(url_for("main.index", tab="batch"))
    try:
        subs, skipped = collect_files(uploads, **_limits())
    except BatchError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.index", tab="batch"))
    notes = [f"{len(subs)} certificate files received."]
    if any(s.name_from_filename for s in subs):
        notes.append("Student names were taken from file names (Google Forms format 'file - Name').")
    notes += [f"Skipped {s}" for s in skipped]
    title = f"Certificate files: {uploads[0][0]}" + (f" and {len(uploads) - 1} more" if len(uploads) > 1 else "")
    job_id = runner().submit("files", title, subs, notes)
    return redirect(url_for("main.job_page", job_id=job_id))


def _job_or_404(job_id: str) -> dict[str, Any]:
    if not _JOB_ID.match(job_id):
        abort(404)
    job = db().get_job(job_id)
    if not job:
        abort(404)
    return job


@bp.route("/jobs/<job_id>")
def job_page(job_id: str) -> Any:
    job = _job_or_404(job_id)
    return render_template("job.html", job=job)


@bp.route("/api/jobs/<job_id>")
def job_api(job_id: str) -> Any:
    job = _job_or_404(job_id)
    return jsonify(job=job, results=db().get_results(job_id))


def _download(data: bytes, mimetype: str, filename: str) -> Response:
    return Response(data, mimetype=mimetype,
                    headers={"Content-Disposition": f"attachment; filename={filename}", "Cache-Control": "no-store"})


@bp.route("/jobs/<job_id>/report.<fmt>")
def job_report(job_id: str, fmt: str) -> Any:
    job = _job_or_404(job_id)
    results = db().get_results(job_id)
    stamp = job["created_at"][:10]
    if fmt == "xlsx":
        return _download(reports.to_xlsx(results, job),
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         f"certificate-verification-{stamp}.xlsx")
    if fmt == "csv":
        return _download(reports.to_csv(results), "text/csv", f"certificate-verification-{stamp}.csv")
    if fmt == "pdf":
        return _download(reports.to_pdf(results, job), "application/pdf", f"certificate-verification-{stamp}.pdf")
    abort(404)


@bp.route("/jobs/<job_id>/items/<int:idx>")
def item_page(job_id: str, idx: int) -> Any:
    job = _job_or_404(job_id)
    result = db().get_result(job_id, idx)
    if not result:
        abort(404)
    return render_template("item.html", job=job, r=result, labels=STATUS_LABELS)


@bp.route("/jobs/<job_id>/items/<int:idx>.pdf")
def item_report(job_id: str, idx: int) -> Any:
    job = _job_or_404(job_id)
    result = db().get_result(job_id, idx)
    if not result:
        abort(404)
    safe = re.sub(r"[^A-Za-z0-9]+", "-", result["student_name"] or result["source"]).strip("-")[:40] or "certificate"
    return _download(reports.item_pdf(result, job), "application/pdf", f"verification-{safe}.pdf")


# ------------------------------------------------------------------ errors

@bp.app_errorhandler(RequestEntityTooLarge)
def too_large(_: Exception) -> Any:
    mb = current_app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
    flash(f"The upload is larger than {mb} MB. Split it into smaller batches.", "error")
    return redirect(url_for("main.index", tab="batch"))


@bp.app_errorhandler(CSRFError)
def csrf_error(_: Exception) -> Any:
    flash("Your session expired. Please try again.", "error")
    return redirect(url_for("main.index"))


@bp.app_errorhandler(404)
def not_found(_: Exception) -> Any:
    return render_template("error.html", title="Not found",
                           message="This page or batch does not exist (old batches are deleted automatically)."), 404


@bp.app_errorhandler(500)
def server_error(_: Exception) -> Any:
    return render_template("error.html", title="Something went wrong",
                           message="An unexpected error occurred. Please try again."), 500
