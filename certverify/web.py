"""HTTP routes for teachers: upload, results, review, reports."""

from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import RequestEntityTooLarge

from . import reports
from .auth import audit
from .batch import TEMPLATE_HEADERS, BatchError, collect_files, parse_sheet
from .db import CHECKED, RUNNING, Database, now
from .extract import PDF_EXT, SUPPORTED_EXT, tesseract_available
from .jobs import JobService
from .models import FAKE, GENUINE, REVIEW, STATUS_LABELS, Submission
from .storage import StorageError

bp = Blueprint("main", __name__)

_JOB_ID = re.compile(r"^[0-9a-f]{32}$")
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff", ".pdf": "application/pdf"}


def db() -> Database:
    return current_app.extensions["db"]


def jobs() -> JobService:
    return current_app.extensions["jobs"]


def is_admin() -> bool:
    return bool(g.user and g.user["role"] == "admin")


# ------------------------------------------------------------------ headers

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
    if g.get("user"):
        resp.headers.setdefault("Cache-Control", "no-store")  # pages contain student data
    if current_app.config.get("ENABLE_HSTS"):
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


# ------------------------------------------------------------------ helpers

def item_view(row: dict, users_by_id: dict[int, str] | None = None) -> dict[str, Any]:
    """Merge a stored item with its automatic result and the teacher's decision."""
    result = json.loads(row["result"]) if row.get("result") else None
    base = {
        "index": row["idx"], "source": row["source"], "student_name": row["student_name"],
        "student_email": row["student_email"], "roll_number": row["roll_number"],
        "file_name": row["file_name"], "input_link": row["link"], "platform": "", "certificate_id": "",
        "verification_url": "", "official": None, "on_certificate": {}, "findings": [], "summary": "",
        "status": None,
    }
    if result:
        base.update({k: v for k, v in result.items() if k in base})
    checked = row["state"] == CHECKED and result is not None
    auto = row["auto_status"] if checked else None
    final = row["review_status"] or auto
    base.update(
        state=row["state"], checked=checked, auto_status=auto,
        auto_label=STATUS_LABELS.get(auto, "Checking…") if auto else "Checking…",
        review_status=row["review_status"], review_note=row["review_note"] or "",
        reviewed_at=row["reviewed_at"] or "",
        reviewed_by=(users_by_id or {}).get(row["reviewed_by"], "") if row["reviewed_by"] else "",
        status=final, status_label=STATUS_LABELS.get(final, "Checking…") if final else "Checking…",
        has_file=bool(row["file_key"]), has_official=bool(row["official_image_key"]),
    )
    return base


def _users_by_id() -> dict[int, str]:
    return {u["id"]: u["name"] for u in db().list_users()}


def job_or_404(job_id: str) -> dict[str, Any]:
    if not _JOB_ID.match(job_id):
        abort(404)
    job = db().get_job(job_id)
    if not job:
        abort(404)
    if not is_admin() and job["created_by"] != g.user["id"]:
        abort(404)  # do not reveal that the batch exists
    return job


def item_or_404(job_id: str, idx: int) -> tuple[dict, dict]:
    job = job_or_404(job_id)
    row = db().get_item(job_id, idx)
    if not row:
        abort(404)
    return job, row


def _limits() -> dict[str, int]:
    cfg = current_app.config
    return dict(max_files=cfg["MAX_FILES_PER_BATCH"],
                max_unzipped_bytes=cfg["MAX_ZIP_UNCOMPRESSED_MB"] * 1024 * 1024,
                max_file_bytes=cfg["MAX_SINGLE_FILE_MB"] * 1024 * 1024)


def _submit(kind: str, title: str, subs: list[Submission], notes: list[str]) -> Any:
    job_id = jobs().submit(g.user["id"], kind, title, subs, notes)
    audit("batch_created", f"{job_id} {kind} {len(subs)} item(s)")
    return redirect(url_for("main.job_page", job_id=job_id))


# ------------------------------------------------------------------ pages

@bp.route("/")
def index() -> Any:
    return render_template("index.html", ocr=tesseract_available(),
                           accept_files=",".join(sorted(SUPPORTED_EXT | {".zip"})),
                           accept_single=",".join(sorted(SUPPORTED_EXT)))


@bp.route("/healthz")
def healthz() -> Any:
    return jsonify(status="ok", ocr=tesseract_available())


@bp.route("/history")
def history() -> Any:
    owner = None if is_admin() else g.user["id"]
    return render_template("history.html", jobs=db().list_jobs(owner), labels=STATUS_LABELS,
                           GENUINE=GENUINE, FAKE=FAKE, REVIEW=REVIEW)


@bp.route("/template.csv")
def template_csv() -> Any:
    buf = io.StringIO()
    csv.writer(buf).writerow(TEMPLATE_HEADERS)
    return Response(buf.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=certificate-form-template.csv"})


@bp.route("/check/single", methods=["POST"])
def check_single() -> Any:
    link = request.form.get("link", "").strip()[:2000]
    name = request.form.get("student_name", "").strip()[:200]
    upload = request.files.get("certificate")
    file_name, data = "", None
    if upload and upload.filename:
        file_name = os.path.basename(upload.filename)
        data = upload.read()
        if os.path.splitext(file_name.lower())[1] not in SUPPORTED_EXT:
            flash("Upload a PDF or an image (PNG/JPG) of the certificate.", "error")
            return redirect(url_for("main.index", tab="single"))
        if len(data) > _limits()["max_file_bytes"]:
            flash("That file is too large.", "error")
            return redirect(url_for("main.index", tab="single"))
    if not link and not data:
        flash("Paste the certificate's verification link or upload the certificate file.", "error")
        return redirect(url_for("main.index", tab="single"))
    sub = Submission(source=file_name or "Single check", student_name=name, link=link,
                     file_name=file_name, file_bytes=data)
    return _submit("single", f"Single check: {name or file_name or link[:60]}", [sub], [])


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
    return _submit("sheet", f"Responses sheet: {os.path.basename(upload.filename)}", subs, info.describe())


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
    first = os.path.basename(uploads[0][0])
    title = f"Certificate files: {first}" + (f" and {len(uploads) - 1} more" if len(uploads) > 1 else "")
    return _submit("files", title, subs, notes)


@bp.route("/jobs/<job_id>")
def job_page(job_id: str) -> Any:
    return render_template("job.html", job=job_or_404(job_id))


@bp.route("/api/jobs/<job_id>")
def job_api(job_id: str) -> Any:
    job = job_or_404(job_id)
    names = _users_by_id()
    return jsonify(job=job, results=[item_view(r, names) for r in db().all_items(job_id)])


@bp.route("/jobs/<job_id>/recheck", methods=["POST"])
def job_recheck(job_id: str) -> Any:
    job_or_404(job_id)
    targets = [r for r in db().all_items(job_id) if r["auto_status"] == REVIEW and not r["review_status"]]
    for r in targets:
        db().update_item(job_id, r["idx"], state="pending")
    if targets:
        db().requeue_job(job_id)
        jobs().wakeup.set()
    audit("batch_recheck", f"{job_id} {len(targets)} item(s)")
    flash(f"Checking {len(targets)} 'Needs review' certificate(s) again." if targets
          else "Nothing to check again: no unreviewed 'Needs review' results.", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/delete", methods=["POST"])
def job_delete(job_id: str) -> Any:
    job = job_or_404(job_id)
    if job["status"] == RUNNING:
        flash("Wait until the batch has finished before deleting it.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    jobs().delete(job_id)
    audit("batch_deleted", f"{job_id} {job['title']}")
    flash("The batch, its results and its uploaded files were deleted.", "message")
    return redirect(url_for("main.history"))


def _download(data: bytes, mimetype: str, filename: str) -> Response:
    return Response(data, mimetype=mimetype,
                    headers={"Content-Disposition": f"attachment; filename={filename}", "Cache-Control": "no-store"})


@bp.route("/jobs/<job_id>/report.<fmt>")
def job_report(job_id: str, fmt: str) -> Any:
    job = job_or_404(job_id)
    names = _users_by_id()
    results = [item_view(r, names) for r in db().all_items(job_id) if r["state"] == CHECKED]
    stamp = job["created_at"][:10]
    audit("report_downloaded", f"{job_id} {fmt}")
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
    job, row = item_or_404(job_id, idx)
    total = job["total"]
    return render_template("item.html", job=job, r=item_view(row, _users_by_id()), labels=STATUS_LABELS,
                           prev_idx=idx - 1 if idx > 0 else None, next_idx=idx + 1 if idx + 1 < total else None)


@bp.route("/jobs/<job_id>/items/<int:idx>/review", methods=["POST"])
def item_review(job_id: str, idx: int) -> Any:
    _, row = item_or_404(job_id, idx)
    decision = request.form.get("decision", "")
    note = request.form.get("note", "").strip()[:2000]
    if decision == "clear":
        db().update_item(job_id, idx, review_status=None, review_note="", reviewed_by=None, reviewed_at=None)
        audit("review_cleared", f"{job_id}/{idx}")
        flash("Teacher decision removed; the automatic result applies again.", "message")
    elif decision in (GENUINE, FAKE):
        overriding = row["auto_status"] in (GENUINE, FAKE) and row["auto_status"] != decision
        if overriding and len(note) < 10:
            flash("Overriding the automatic result needs a short reason (at least 10 characters).", "error")
            return redirect(url_for("main.item_page", job_id=job_id, idx=idx))
        db().update_item(job_id, idx, review_status=decision, review_note=note, reviewed_by=g.user["id"],
                         reviewed_at=now())
        audit("review_set", f"{job_id}/{idx} {row['auto_status']} -> {decision}")
        flash(f"Marked as {STATUS_LABELS[decision]}.", "message")
    else:
        abort(400)
    if request.form.get("go") == "next" and idx + 1 < db().get_job(job_id)["total"]:
        return redirect(url_for("main.item_page", job_id=job_id, idx=idx + 1))
    return redirect(url_for("main.item_page", job_id=job_id, idx=idx))


@bp.route("/jobs/<job_id>/items/<int:idx>/recheck", methods=["POST"])
def item_recheck(job_id: str, idx: int) -> Any:
    item_or_404(job_id, idx)
    jobs().recheck(job_id, idx)
    audit("item_recheck", f"{job_id}/{idx}")
    flash("Checking this certificate again…", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/items/<int:idx>.pdf")
def item_report(job_id: str, idx: int) -> Any:
    job, row = item_or_404(job_id, idx)
    r = item_view(row, _users_by_id())
    if not r["checked"]:
        abort(404)
    safe = re.sub(r"[^A-Za-z0-9]+", "-", r["student_name"] or r["source"]).strip("-")[:40] or "certificate"
    return _download(reports.item_pdf(r, job), "application/pdf", f"verification-{safe}.pdf")


@bp.route("/jobs/<job_id>/items/<int:idx>/preview.png")
def item_preview(job_id: str, idx: int) -> Any:
    """First page of the uploaded certificate, re-rendered as PNG (never served raw)."""
    _, row = item_or_404(job_id, idx)
    if not row["file_key"]:
        abort(404)
    try:
        data = current_app.extensions["storage"].get(row["file_key"])
    except StorageError:
        abort(404)
    png = reports.preview_png(row["file_name"], data)
    if png is None:
        abort(404)
    return Response(png, mimetype="image/png", headers={"Cache-Control": "private, no-store"})


@bp.route("/jobs/<job_id>/items/<int:idx>/official.jpg")
def item_official(job_id: str, idx: int) -> Any:
    _, row = item_or_404(job_id, idx)
    if not row["official_image_key"]:
        abort(404)
    try:
        data = current_app.extensions["storage"].get(row["official_image_key"])
    except StorageError:
        abort(404)
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "private, no-store"})


@bp.route("/jobs/<job_id>/items/<int:idx>/original")
def item_original(job_id: str, idx: int) -> Any:
    _, row = item_or_404(job_id, idx)
    if not row["file_key"]:
        abort(404)
    try:
        data = current_app.extensions["storage"].get(row["file_key"])
    except StorageError:
        abort(404)
    ext = os.path.splitext(row["file_name"].lower())[1]
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", row["file_name"])[:80] or f"certificate{ext}"
    audit("file_downloaded", f"{job_id}/{idx}")
    return _download(data, _IMAGE_TYPES.get(ext, "application/octet-stream"), safe)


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


@bp.app_errorhandler(403)
def forbidden(_: Exception) -> Any:
    return render_template("error.html", title="Not allowed",
                           message="Only administrators can open this page."), 403


@bp.app_errorhandler(404)
def not_found(_: Exception) -> Any:
    return render_template("error.html", title="Not found",
                           message="This page or batch does not exist, or it belongs to another user."), 404


@bp.app_errorhandler(500)
def server_error(_: Exception) -> Any:
    return render_template("error.html", title="Something went wrong",
                           message="An unexpected error occurred. Please try again."), 500


__all__ = ["bp", "item_view", "PDF_EXT"]
