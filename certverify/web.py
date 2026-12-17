"""HTTP routes for teachers: upload, results, review, reports."""

from __future__ import annotations

import csv
import difflib
import io
import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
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
from . import settings as site_settings
from .auth import audit
from .batch import TEMPLATE_HEADERS, BatchError, attach_files_to_rows, collect_files, parse_sheet
from .db import CHECKED, DRAFT, FINALIZED, QUEUED, RUNNING, Database, now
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
        technical=(result or {}).get("technical") or {}, duplicates=(result or {}).get("duplicates") or [],
        platform_key=(result or {}).get("platform_key", ""),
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


def _submit(kind: str, title: str, subs: list[Submission], notes: list[str], class_section: str = "") -> Any:
    job_id = jobs().submit(g.user["id"], kind, title, subs, notes, class_section=class_section)
    audit("batch_created", f"{job_id} {kind} {len(subs)} item(s)")
    return redirect(url_for("main.job_page", job_id=job_id))


def _site() -> dict:
    return site_settings.load(db())


def _logo() -> bytes | None:
    uploaded = site_settings.read_logo(current_app.config["DATA_DIR"])
    if uploaded is not None:
        return uploaded
    emblem = Path(current_app.static_folder or "") / "bnmit-emblem.png"  # default BNMIT emblem on reports
    return emblem.read_bytes() if emblem.is_file() else None


def _owner_filter() -> int | None:
    return None if is_admin() else g.user["id"]


def _locked(job: dict) -> bool:
    return job.get("phase") == FINALIZED


def diff_words(a: str, b: str) -> list[tuple[str, bool]]:
    """Words of `a`, each marked True when it does not appear in `b` (for highlighting)."""
    wa, wb = (a or "").split(), (b or "").split()
    sm = difflib.SequenceMatcher(a=[w.lower() for w in wa], b=[w.lower() for w in wb], autojunk=False)
    out: list[tuple[str, bool]] = []
    for op, i1, i2, _, _ in sm.get_opcodes():
        out += [(w, op != "equal") for w in wa[i1:i2]]
    return out


@bp.app_template_global()
def highlight(a: str, b: str) -> list[tuple[str, bool]]:
    return diff_words(a, b)


def _collect_uploads(require: bool) -> tuple[list[Submission], list[str], str] | None:
    """Read whatever the teacher uploaded on the batch form: a responses sheet,
    certificate files / ZIP, and/or pasted links. Returns None after flashing a problem."""
    subs: list[Submission] = []
    notes: list[str] = []
    kind = ""
    sheet_rows: list[Submission] = []
    sheet = request.files.get("sheet")
    if sheet and sheet.filename:
        try:
            got, info = parse_sheet(sheet.filename, sheet.read(), current_app.config["MAX_ROWS_PER_SHEET"])
        except BatchError as exc:
            flash(str(exc), "error")
            return None
        sheet_rows = got
        subs += got
        notes += [f"Sheet {os.path.basename(sheet.filename)}: " + n for n in info.describe()]
        kind = "sheet"
    uploads = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
    if uploads:
        try:
            got, skipped = collect_files(uploads, **_limits())
        except BatchError as exc:
            flash(str(exc), "error")
            return None
        notes.append(f"{len(got)} certificate file(s) received.")
        if sheet_rows:
            subs, attached = attach_files_to_rows(subs, got)
            if attached:
                notes.append(f"{attached} file(s) matched to their student's row in the sheet (by USN or name).")
        else:
            subs += got
        if any(s.name_from_filename for s in got):
            notes.append("Student names were taken from file names (Google Forms format 'file - Name').")
        notes += [f"Skipped {s}" for s in skipped]
        kind = kind or "files"
    pasted = request.form.get("links", "").strip()
    if pasted:
        lines = [ln.strip() for ln in pasted.splitlines() if ln.strip()][: current_app.config["MAX_ROWS_PER_SHEET"]]
        for n, line in enumerate(lines, 1):
            name, _, link = line.rpartition(",") if "," in line else ("", "", line)
            subs.append(Submission(source=f"Pasted link {n}", student_name=name.strip()[:200],
                                   link=link.strip()[:2000]))
        notes.append(f"{len(lines)} pasted link(s).")
        kind = kind or "links"
    if require and not subs:
        flash("Add a responses sheet, certificate files or links first.", "error")
        return None
    if len(subs) > current_app.config["MAX_FILES_PER_BATCH"] * 4:
        flash("That is too many certificates for one batch. Split it into smaller batches.", "error")
        return None
    return subs, notes, kind or "mixed"


# ------------------------------------------------------------------ pages

@bp.route("/")
def index() -> Any:
    """Dashboard: the answers a teacher needs at a glance, and four actions."""
    owner = _owner_filter()
    counts = db().dashboard_counts(owner)
    all_jobs = db().list_jobs(owner, limit=200)
    processing = [j for j in all_jobs if j["display_status"] == "Processing"]
    attention = db().attention_items(owner, limit=12)
    for a in attention:
        res = json.loads(a["result"]) if a.get("result") else {}
        a["summary"] = res.get("summary", "")
    site = _site()
    return render_template("dashboard.html", counts=counts, processing=processing, attention=attention,
                           recent=[j for j in all_jobs if j["display_status"] != "Processing"][:6],
                           has_demo=any(j.get("is_demo") for j in all_jobs), labels=STATUS_LABELS,
                           demo_enabled=bool(current_app.config.get("ENABLE_DEMO")),
                           today=datetime.now().strftime("%d/%m/%Y"),
                           ocr=tesseract_available(), needs_setup=is_admin() and not site.get("setup_complete"))


@bp.route("/new")
def new_batch() -> Any:
    return render_template("new_batch.html", ocr=tesseract_available(),
                           accept_files=",".join(sorted(SUPPORTED_EXT | {".zip"})))


@bp.route("/single")
def single() -> Any:
    return render_template("single.html", ocr=tesseract_available(),
                           accept_single=",".join(sorted(SUPPORTED_EXT)))


@bp.route("/healthz")
def healthz() -> Any:
    return jsonify(status="ok", app="certverify", ocr=tesseract_available())


@bp.route("/batches")
@bp.route("/history")
def history() -> Any:
    return render_template("history.html", jobs=db().list_jobs(_owner_filter(), limit=500), labels=STATUS_LABELS,
                           GENUINE=GENUINE, FAKE=FAKE, REVIEW=REVIEW)


@bp.route("/reviews")
def reviews() -> Any:
    rows = db().pending_reviews(_owner_filter())
    for r in rows:
        res = json.loads(r["result"]) if r.get("result") else {}
        r["summary"] = res.get("summary", "")
        r["platform"] = res.get("platform", "")
    return render_template("reviews.html", rows=rows)


@bp.route("/duplicates")
def duplicates() -> Any:
    groups: dict[str, dict] = {}
    for row in db().duplicate_items(_owner_filter()):
        res = json.loads(row["result"]) if row.get("result") else {}
        for dup in res.get("duplicates") or []:
            subs = dup["submissions"]
            first = subs[0]
            key = "|".join(sorted(f"{s['job_id']}:{s['idx']}" for s in subs))
            groups.setdefault(key, {"category": dup["category"], "reason": dup["reason"],
                                    "certificate_id": res.get("certificate_id", ""),
                                    "file_sha256": (res.get("technical") or {}).get("file_sha256", ""),
                                    "first": first, "submissions": subs, "title": row["title"]})
    return render_template("duplicates.html", groups=list(groups.values()))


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
    roll = request.form.get("roll_number", "").strip()[:100]
    upload = request.files.get("certificate")
    file_name, data = "", None
    if upload and upload.filename:
        file_name = os.path.basename(upload.filename.replace("\\", "/"))
        data = upload.read()
        if os.path.splitext(file_name.lower())[1] not in SUPPORTED_EXT:
            flash("Upload a PDF or an image (PNG/JPG) of the certificate.", "error")
            return redirect(url_for("main.single"))
        if len(data) > _limits()["max_file_bytes"]:
            flash("That file is too large.", "error")
            return redirect(url_for("main.single"))
    if not link and not data:
        flash("Paste the certificate's verification link or upload the certificate file.", "error")
        return redirect(url_for("main.single"))
    sub = Submission(source=file_name or "Single check", student_name=name, roll_number=roll, link=link,
                     file_name=file_name, file_bytes=data)
    return _submit("single", f"Single check: {name or file_name or link[:60]}", [sub], [])


@bp.route("/batches/new", methods=["POST"])
def create_batch() -> Any:
    """Create a batch from the New Batch form: start now, or keep it as a draft."""
    title = request.form.get("title", "").strip()[:300]
    class_section = request.form.get("class_section", "").strip()[:200]
    if not title:
        flash("Give the batch a name, e.g. '6th Sem AIML - Coursera certificates'.", "error")
        return redirect(url_for("main.new_batch"))
    draft = request.form.get("action") == "draft"
    collected = _collect_uploads(require=not draft)
    if collected is None:
        return redirect(url_for("main.new_batch"))
    subs, notes, kind = collected
    job_id = jobs().submit(g.user["id"], kind, title, subs, notes, draft=draft, class_section=class_section)
    audit("batch_created", f"{job_id} {kind} {len(subs)} item(s){' (draft)' if draft else ''}")
    if draft:
        flash("Draft saved. Add more uploads, then press 'Start checking'.", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


# Older one-step forms (kept for bookmarks and the API-less quick path).
@bp.route("/check/sheet", methods=["POST"])
def check_sheet() -> Any:
    upload = request.files.get("sheet")
    if not upload or not upload.filename:
        flash("Choose the responses file (.xlsx or .csv) first.", "error")
        return redirect(url_for("main.new_batch"))
    try:
        subs, info = parse_sheet(upload.filename, upload.read(), current_app.config["MAX_ROWS_PER_SHEET"])
    except BatchError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.new_batch"))
    return _submit("sheet", f"Responses sheet: {os.path.basename(upload.filename)}", subs, info.describe())


@bp.route("/check/files", methods=["POST"])
def check_files() -> Any:
    uploads = [(f.filename, f.read()) for f in request.files.getlist("files") if f and f.filename]
    if not uploads:
        flash("Choose the certificate files (PDF, images or a ZIP) first.", "error")
        return redirect(url_for("main.new_batch"))
    try:
        subs, skipped = collect_files(uploads, **_limits())
    except BatchError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.new_batch"))
    notes = [f"{len(subs)} certificate files received."]
    if any(s.name_from_filename for s in subs):
        notes.append("Student names were taken from file names (Google Forms format 'file - Name').")
    notes += [f"Skipped {s}" for s in skipped]
    first = os.path.basename(uploads[0][0])
    title = f"Certificate files: {first}" + (f" and {len(uploads) - 1} more" if len(uploads) > 1 else "")
    return _submit("files", title, subs, notes)


@bp.route("/jobs/<job_id>")
def job_page(job_id: str) -> Any:
    job = job_or_404(job_id)
    draft_items = db().all_items(job_id) if job["phase"] == DRAFT else []
    return render_template("job.html", job=job, draft_items=draft_items,
                           accept_files=",".join(sorted(SUPPORTED_EXT | {".zip"})))


@bp.route("/jobs/<job_id>/add", methods=["POST"])
def job_add(job_id: str) -> Any:
    job = job_or_404(job_id)
    if job["phase"] != DRAFT:
        flash("Uploads can only be added while the batch is a draft.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    collected = _collect_uploads(require=True)
    if collected is not None:
        subs, notes, _ = collected
        jobs().add_to_draft(job_id, subs, notes)
        audit("batch_items_added", f"{job_id} {len(subs)} item(s)")
        flash(f"Added {len(subs)} certificate(s) to the draft.", "message")
        if request.form.get("action") == "start":
            return job_start(job_id)
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/start", methods=["POST"])
def job_start(job_id: str) -> Any:
    job = job_or_404(job_id)
    if job["phase"] != DRAFT:
        return redirect(url_for("main.job_page", job_id=job_id))
    if not db().next_index(job_id):
        flash("The draft is empty: add a sheet, files or links first.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    jobs().start(job_id)
    audit("batch_started", job_id)
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/api/jobs/<job_id>")
def job_api(job_id: str) -> Any:
    job = job_or_404(job_id)
    names = _users_by_id()
    return jsonify(job=job, results=[item_view(r, names) for r in db().all_items(job_id)])


@bp.route("/jobs/<job_id>/recheck", methods=["POST"])
def job_recheck(job_id: str) -> Any:
    job = job_or_404(job_id)
    if _locked(job):
        flash("This batch is finalized. Reopen it first.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    # Teacher decisions are never touched: only automatic 'Needs review' results without a decision.
    targets = [r for r in db().all_items(job_id) if r["auto_status"] == REVIEW and r["review_status"] in (None, REVIEW)]
    for r in targets:
        db().update_item(job_id, r["idx"], state="pending")
    if targets:
        db().requeue_job(job_id)
        jobs().wakeup.set()
    audit("batch_recheck", f"{job_id} {len(targets)} item(s)")
    flash(f"Checking {len(targets)} 'Needs review' certificate(s) again. Teacher decisions are kept." if targets
          else "Nothing to check again: no undecided 'Needs review' results.", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/finalize", methods=["POST"])
def job_finalize(job_id: str) -> Any:
    job = job_or_404(job_id)
    if job["display_status"] != "Needs Review":
        flash("Only a batch that has finished checking can be finalized.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    pending = sum(1 for r in db().all_items(job_id)
                  if r["auto_status"] == REVIEW and r["review_status"] in (None, REVIEW))
    if pending and not request.form.get("accept_pending"):
        flash(f"{pending} certificate(s) still need review. Review them, or tick the box to finalize anyway "
              "(they will stay 'Needs review' in the report).", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    db().update_job(job_id, phase=FINALIZED, finalized_at=now(), finalized_by=g.user["id"])
    audit("batch_finalized", f"{job_id} ({pending} unresolved)")
    removed = ""
    if _site().get("retention") == "finalize":
        jobs().delete_files(job_id)
        removed = " Uploaded certificate files were deleted (retention setting)."
    flash("Batch finalized: decisions are locked and the reports are final." + removed, "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/reopen", methods=["POST"])
def job_reopen(job_id: str) -> Any:
    job = job_or_404(job_id)
    if _locked(job):
        db().update_job(job_id, phase="active", finalized_at=None, finalized_by=None)
        audit("batch_reopened", job_id)
        flash("Batch reopened. Existing teacher decisions were kept.", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/delete", methods=["GET", "POST"])
def job_delete(job_id: str) -> Any:
    job = job_or_404(job_id)
    items = db().all_items(job_id)
    info = {"items": len(items), "decisions": sum(1 for r in items if r["review_status"]),
            "files": sum(1 for r in items if r["file_key"])}
    if request.method == "GET":
        return render_template("delete.html", job=job, info=info)
    if job["status"] == RUNNING:
        flash("Wait until the batch has finished before deleting it.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    what = request.form.get("what", "all")
    if not request.form.get("confirm"):
        flash("Tick the box to confirm.", "error")
        return redirect(url_for("main.job_delete", job_id=job_id))
    if what == "files":
        jobs().delete_files(job_id)
        audit("batch_files_deleted", f"{job_id} {job['title']}")
        flash("The uploaded certificate files were deleted. Results and teacher decisions were kept.", "message")
        return redirect(url_for("main.job_page", job_id=job_id))
    jobs().delete(job_id)
    audit("batch_deleted", f"{job_id} {job['title']} ({info['decisions']} teacher decision(s))")
    flash("The batch, its results, teacher decisions and uploaded files were deleted.", "message")
    return redirect(url_for("main.history"))


def _download(data: bytes, mimetype: str, filename: str) -> Response:
    return Response(data, mimetype=mimetype,
                    headers={"Content-Disposition": f"attachment; filename={filename}", "Cache-Control": "no-store"})


def _safe_name(text: str, fallback: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-")[:50] or fallback


def _checked_results(job_id: str) -> list[dict]:
    names = _users_by_id()
    return [item_view(r, names) for r in db().all_items(job_id) if r["state"] == CHECKED]


@bp.route("/jobs/<job_id>/report.<fmt>")
def job_report(job_id: str, fmt: str) -> Any:
    job = job_or_404(job_id)
    results = _checked_results(job_id)
    stamp = job["created_at"][:10]
    site, logo = _site(), _logo()
    audit("report_downloaded", f"{job_id} {fmt}")
    if fmt == "xlsx":
        return _download(reports.to_xlsx(results, job, site),
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         f"certificate-verification-{stamp}.xlsx")
    if fmt == "csv":
        return _download(reports.to_csv(results), "text/csv", f"certificate-verification-{stamp}.csv")
    if fmt == "pdf":
        return _download(reports.to_pdf(results, job, site, logo), "application/pdf",
                         f"certificate-verification-{stamp}.pdf")
    if fmt == "class.pdf":
        return _download(reports.class_summary_pdf(results, job, site, logo), "application/pdf",
                         f"class-summary-{_safe_name(job.get('class_section') or job['title'], 'batch')}.pdf")
    abort(404)


def _review_summary_csv(job_id: str, results: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["#", "Student", "Automatic result", "Teacher decision", "Teacher note", "Reviewed by", "Reviewed at"])
    for r in results:
        w.writerow([r["index"] + 1, reports._safe_cell(r["student_name"] or r["source"]),
                    STATUS_LABELS.get(r["auto_status"], ""),
                    STATUS_LABELS.get(r["review_status"], "") if r["review_status"] else "",
                    reports._safe_cell(r["review_note"]), r["reviewed_by"], r["reviewed_at"]])
    w.writerow([])
    w.writerow(["Activity log for this batch"])
    w.writerow(["When (UTC)", "Who", "Action", "Detail"])
    for a in reversed(db().list_audit(limit=5000)):
        if job_id in a["detail"]:
            w.writerow([a["at"], a["user_email"], a["action"], reports._safe_cell(a["detail"])])
    return buf.getvalue().encode("utf-8-sig")


@bp.route("/jobs/<job_id>/package.zip")
def job_package(job_id: str) -> Any:
    """Verification package: everything an evaluator needs, in one ZIP."""
    job = job_or_404(job_id)
    if job["phase"] != FINALIZED:
        flash("Finalize the batch first; the package is the final record.", "error")
        return redirect(url_for("main.job_page", job_id=job_id))
    results = _checked_results(job_id)
    site, logo = _site(), _logo()
    individual = bool(request.args.get("individual"))
    originals = bool(request.args.get("originals"))
    base = _safe_name(job["title"], "batch")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{base}/summary.pdf", reports.to_pdf(results, job, site, logo))
        zf.writestr(f"{base}/class-summary.pdf", reports.class_summary_pdf(results, job, site, logo))
        zf.writestr(f"{base}/results.xlsx", reports.to_xlsx(results, job, site))
        zf.writestr(f"{base}/results.csv", reports.to_csv(results))
        zf.writestr(f"{base}/review-and-audit-summary.csv", _review_summary_csv(job_id, results))
        readme = [f"Verification package: {job['title']}", f"Created: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
                  f"Finalized: {(job.get('finalized_at') or '')[:16].replace('T', ' ')} UTC"]
        if job.get("is_demo"):
            readme.insert(0, "DEMO DATA - synthetic examples, not real students or certificates.")
        zf.writestr(f"{base}/README.txt", "\r\n".join(readme) + "\r\n")
        for r in results:
            who = _safe_name(r["student_name"] or r["source"], f"item-{r['index'] + 1}")
            if individual:
                zf.writestr(f"{base}/students/{r['index'] + 1:03d}-{who}.pdf", reports.item_pdf(r, job, site, logo))
            if originals and r["has_file"]:
                row = db().get_item(job_id, r["index"])
                try:
                    data = current_app.extensions["storage"].get(row["file_key"])
                except StorageError:
                    continue
                ext = os.path.splitext(row["file_name"].lower())[1][:6] or ".bin"
                zf.writestr(f"{base}/original-certificates/{r['index'] + 1:03d}-{who}{ext}", data)
    audit("package_downloaded", f"{job_id} individual={individual} originals={originals}")
    return _download(buf.getvalue(), "application/zip", f"verification-package-{base}.zip")


def _neighbours(job_id: str, idx: int) -> dict[str, int | None]:
    rows = db().all_items(job_id)
    idxs = [r["idx"] for r in rows]
    pos = idxs.index(idx) if idx in idxs else 0
    pending = [r["idx"] for r in rows if r["state"] == CHECKED and r["auto_status"] == REVIEW
               and r["review_status"] in (None, REVIEW)]
    after = [i for i in pending if i > idx] or [i for i in pending if i != idx]
    return {"prev": idxs[pos - 1] if pos > 0 else None, "next": idxs[pos + 1] if pos + 1 < len(idxs) else None,
            "next_pending": after[0] if after else None, "pending_left": len(pending), "position": pos + 1,
            "count": len(idxs)}


@bp.route("/jobs/<job_id>/items/<int:idx>")
def item_page(job_id: str, idx: int) -> Any:
    job, row = item_or_404(job_id, idx)
    nav = _neighbours(job_id, idx)
    return render_template("item.html", job=job, r=item_view(row, _users_by_id()), labels=STATUS_LABELS,
                           nav=nav, locked=_locked(job), prev_idx=nav["prev"], next_idx=nav["next"])


@bp.route("/jobs/<job_id>/items/<int:idx>/review", methods=["POST"])
def item_review(job_id: str, idx: int) -> Any:
    job, row = item_or_404(job_id, idx)
    if _locked(job):
        flash("This batch is finalized, so decisions are locked. Reopen the batch to change them.", "error")
        return redirect(url_for("main.item_page", job_id=job_id, idx=idx))
    decision = request.form.get("decision", "")
    note = request.form.get("note", "").strip()[:2000]
    if decision == "clear":
        db().update_item(job_id, idx, review_status=None, review_note="", reviewed_by=None, reviewed_at=None)
        audit("review_cleared", f"{job_id}/{idx}")
        flash("Teacher decision removed; the automatic result applies again.", "message")
    elif decision in (GENUINE, FAKE, REVIEW):
        overriding = row["auto_status"] in (GENUINE, FAKE) and row["auto_status"] != decision
        if overriding and len(note) < 10:
            flash("Overriding the automatic result needs a short reason (at least 10 characters).", "error")
            return redirect(url_for("main.item_page", job_id=job_id, idx=idx))
        db().update_item(job_id, idx, review_status=decision, review_note=note, reviewed_by=g.user["id"],
                         reviewed_at=now())
        audit("review_set", f"{job_id}/{idx} {row['auto_status']} -> {decision}")
        flash(f"Saved: {STATUS_LABELS[decision]}." if decision != REVIEW else "Kept as 'Needs review'.", "message")
    else:
        abort(400)
    go = request.form.get("go")
    if go == "next":
        nav = _neighbours(job_id, idx)
        target = nav["next_pending"] if nav["next_pending"] is not None else nav["next"]
        if target is not None:
            return redirect(url_for("main.item_page", job_id=job_id, idx=target))
    return redirect(url_for("main.item_page", job_id=job_id, idx=idx))


@bp.route("/jobs/<job_id>/items/<int:idx>/recheck", methods=["POST"])
def item_recheck(job_id: str, idx: int) -> Any:
    job, row = item_or_404(job_id, idx)
    if _locked(job):
        flash("This batch is finalized. Reopen it to check certificates again.", "error")
        return redirect(url_for("main.item_page", job_id=job_id, idx=idx))
    if row["file_name"] and not row["file_key"]:
        flash("The uploaded file was already deleted (retention setting), so only the link can be checked again.",
              "message")
    jobs().recheck(job_id, idx)
    audit("item_recheck", f"{job_id}/{idx}")
    flash("Checking this certificate again… Your decision (if any) is kept.", "message")
    return redirect(url_for("main.job_page", job_id=job_id))


@bp.route("/jobs/<job_id>/items/<int:idx>.pdf")
def item_report(job_id: str, idx: int) -> Any:
    job, row = item_or_404(job_id, idx)
    r = item_view(row, _users_by_id())
    if not r["checked"]:
        abort(404)
    return _download(reports.item_pdf(r, job, _site(), _logo()), "application/pdf",
                     f"verification-{_safe_name(r['student_name'] or r['source'], 'certificate')}.pdf")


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
    return redirect(url_for("main.new_batch"))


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


__all__ = ["bp", "item_view", "diff_words", "PDF_EXT", "QUEUED"]
