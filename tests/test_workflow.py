"""Phase-4 workflow: wizard/settings, drafts, finalize, retention, duplicates,
demo data, verification package, backup/restore. Synthetic data only."""

import io
import json
import re
import sqlite3
import zipfile

import pytest
from werkzeug.security import generate_password_hash

from certverify import backup as B
from certverify import create_app, demo
from certverify.batch import collect_files
from certverify.db import Database
from certverify.engine import Context, finalize_batch, verify
from certverify.extract import extract, hash_distance, image_hash
from certverify.jobs import drain
from certverify.models import FAKE, GENUINE, REVIEW, Submission
from certverify.web import diff_words
from tests.conftest import OTHER_ID, OWNER_ID, needs_ocr, udemy_certificate

PASSWORD = "correct-horse-battery"


@pytest.fixture
def app(tmp_path, official_fetcher):
    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "DATA_DIR": str(tmp_path),
                      "SECRET_KEY": "test"}, start_worker=False)
    app.extensions["jobs"].fetcher = official_fetcher
    db = app.extensions["db"]
    db.create_user("admin@college.edu", "Admin Teacher", generate_password_hash(PASSWORD), "admin")
    db.create_user("staff@college.edu", "Staff Teacher", generate_password_hash(PASSWORD), "staff")
    return app


def client_for(app, email):
    c = app.test_client()
    assert c.post("/login", data={"email": email, "password": PASSWORD}).status_code == 302
    return c


@pytest.fixture
def admin(app):
    return client_for(app, "admin@college.edu")


@pytest.fixture
def staff(app):
    return client_for(app, "staff@college.edu")


def job_id_from(resp):
    return re.search(r"/jobs/([0-9a-f]{32})", resp.headers["Location"]).group(1)


def run(app):
    drain(app.extensions["jobs"])


def png_bytes():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (120, 60), (10, 80, 160)).save(buf, "PNG")
    return buf.getvalue()


# ------------------------------------------------------------------ wizard & settings

def test_first_run_wizard_saves_branding(app, admin):
    assert b"Finish setting up" in admin.get("/").data
    r = admin.post("/welcome", data={"institution_name": "Sample Institute", "department": "AIML",
                                     "academic_year": "2025-26", "retention": "30",
                                     "logo": (io.BytesIO(png_bytes()), "logo.png")},
                   content_type="multipart/form-data")
    assert r.status_code == 302
    page = admin.get("/").data
    assert b"Sample Institute" in page and b"Finish setting up" not in page
    assert admin.get("/branding/logo.png").data.startswith(b"\x89PNG")
    s = app.extensions["db"].get_settings()
    assert s["retention"] == "30" and s["setup_complete"] == "1"


def test_logo_must_be_a_real_image_and_settings_are_admin_only(app, admin, staff):
    r = admin.post("/settings", data={"retention": "90", "logo": (io.BytesIO(b"<svg onload=alert(1)>"), "x.png")},
                   content_type="multipart/form-data", follow_redirects=True)
    assert b"could not be read" in r.data
    assert staff.get("/settings").status_code == 403
    assert staff.get("/backup").status_code == 403
    assert staff.post("/demo/load").status_code == 403


# ------------------------------------------------------------------ batch workflow

def test_draft_add_start_finalize_and_package(app, admin):
    r = admin.post("/batches/new", data={"title": "6th Sem AIML - Udemy", "class_section": "AIML-A",
                                         "action": "draft",
                                         "links": f"Priya Sharma, https://ude.my/{OWNER_ID}"})
    job = job_id_from(r)
    db = app.extensions["db"]
    assert db.get_job(job)["display_status"] == "Draft"
    run(app)  # a draft is never processed
    assert db.get_job(job)["done"] == 0
    admin.post(f"/jobs/{job}/add", data={"action": "add", "files": (io.BytesIO(udemy_certificate()), "c.jpg")},
               content_type="multipart/form-data")
    assert db.get_job(job)["total"] == 2
    admin.post(f"/jobs/{job}/start")
    assert db.get_job(job)["display_status"] == "Processing"
    run(app)
    j = db.get_job(job)
    assert j["display_status"] == "Needs Review" and j["done"] == 2

    # package only after finalizing
    assert admin.get(f"/jobs/{job}/package.zip").status_code == 302
    admin.post(f"/jobs/{job}/finalize", data={"accept_pending": "1"})
    assert db.get_job(job)["display_status"] == "Completed"
    # decisions are locked
    admin.post(f"/jobs/{job}/items/0/review", data={"decision": FAKE, "note": "trying to change it"})
    assert db.get_item(job, 0)["review_status"] is None
    z = zipfile.ZipFile(io.BytesIO(admin.get(f"/jobs/{job}/package.zip?individual=1&originals=1").data))
    names = z.namelist()
    for part in ("summary.pdf", "class-summary.pdf", "results.xlsx", "results.csv", "review-and-audit-summary.csv",
                 "README.txt"):
        assert any(n.endswith(part) for n in names), part
    assert sum("/students/" in n for n in names) == 2
    assert sum("/original-certificates/" in n for n in names) == 1
    assert admin.get(f"/jobs/{job}/report.class.pdf").data.startswith(b"%PDF")
    # reopen keeps decisions possible again
    admin.post(f"/jobs/{job}/reopen")
    admin.post(f"/jobs/{job}/items/0/review", data={"decision": GENUINE})
    assert db.get_item(job, 0)["review_status"] == GENUINE


def test_finalize_requires_confirmation_when_reviews_are_pending(app, admin):
    job = job_id_from(admin.post("/batches/new", data={"title": "T", "action": "start",
                                                      "links": "https://www.credly.com/badges/"
                                                               "11111111-2222-4333-8444-555555555555"}))
    run(app)
    admin.post(f"/jobs/{job}/finalize")
    assert app.extensions["db"].get_job(job)["phase"] != "finalized"


def test_recheck_keeps_teacher_decisions(app, admin):
    job = job_id_from(admin.post("/batches/new", data={"title": "T", "action": "start",
                                                      "links": "https://www.credly.com/badges/"
                                                               "11111111-2222-4333-8444-555555555555"}))
    run(app)
    admin.post(f"/jobs/{job}/items/0/review", data={"decision": GENUINE, "note": "checked on credly"})
    admin.post(f"/jobs/{job}/recheck")
    admin.post(f"/jobs/{job}/items/0/recheck")
    run(app)
    item = app.extensions["db"].get_item(job, 0)
    assert item["review_status"] == GENUINE and item["review_note"] == "checked on credly"


def test_keep_needs_review_and_review_queue(app, admin):
    job = job_id_from(admin.post("/batches/new", data={"title": "T", "action": "start",
                                                      "links": "https://www.credly.com/badges/"
                                                               "11111111-2222-4333-8444-555555555555"}))
    run(app)
    assert b"Start reviewing (1)" in admin.get("/reviews").data
    r = admin.post(f"/jobs/{job}/items/0/review", data={"decision": REVIEW, "note": "asked student"})
    assert r.status_code == 302
    assert app.extensions["db"].get_item(job, 0)["review_status"] == REVIEW
    assert b"kept as" in admin.get("/reviews").data  # still pending, visibly kept


def test_dashboard_counts_and_staff_isolation(app, admin, staff):
    staff.post("/check/single", data={"student_name": "Priya Sharma", "link": f"https://ude.my/{OWNER_ID}"})
    admin.post("/check/single", data={"student_name": "Anil Kumar", "link": f"https://ude.my/{OWNER_ID}"})
    run(app)
    db = app.extensions["db"]
    assert db.dashboard_counts(None)["submitted"] == 2
    staff_counts = db.dashboard_counts(db.get_user_by_email("staff@college.edu")["id"])
    assert staff_counts["submitted"] == 1 and staff_counts.get(GENUINE) == 1
    assert b"Anil Kumar" not in staff.get("/").data


# ------------------------------------------------------------------ retention & deletion

def test_retention_on_finalize_deletes_files_but_keeps_results(app, admin, tmp_path):
    app.extensions["db"].set_settings({"retention": "finalize"})
    job = job_id_from(admin.post("/check/single", data={
        "student_name": "Priya Sharma", "certificate": (io.BytesIO(udemy_certificate()), "c.jpg")},
        content_type="multipart/form-data"))
    run(app)
    assert (tmp_path / "uploads" / job).is_dir()
    admin.post(f"/jobs/{job}/finalize", data={"accept_pending": "1"})
    assert not (tmp_path / "uploads" / job).exists()
    item = app.extensions["db"].get_item(job, 0)
    assert item["file_key"] is None and item["result"] and item["file_sha256"]


def test_retention_by_age(app, tmp_path):
    service = app.extensions["jobs"]
    job = service.submit(None, "files", "old", [Submission("a.jpg", file_name="a.jpg", file_bytes=b"x")], [])
    drain(service)
    db = app.extensions["db"]
    db.update_job(job, created_at="2000-01-01T00:00:00+00:00")
    assert service.apply_retention("keep") == 0
    assert service.apply_retention("30") == 1
    assert db.get_item(job, 0)["file_key"] is None
    assert db.get_job(job) is not None  # results stay


def test_delete_only_files_keeps_decisions(app, admin, tmp_path):
    job = job_id_from(admin.post("/check/single", data={
        "student_name": "Priya Sharma", "certificate": (io.BytesIO(udemy_certificate()), "c.jpg")},
        content_type="multipart/form-data"))
    run(app)
    admin.post(f"/jobs/{job}/items/0/review", data={"decision": GENUINE})
    admin.post(f"/jobs/{job}/delete", data={"what": "files", "confirm": "1"})
    assert not (tmp_path / "uploads" / job).exists()
    assert app.extensions["db"].get_item(job, 0)["review_status"] == GENUINE


# ------------------------------------------------------------------ duplicates

def _results(subs, fetcher):
    ctx = Context(fetcher)
    return [verify(s, ctx, i) for i, s in enumerate(subs)]


def test_same_student_twice_is_a_duplicate_submission_not_fake(official_fetcher):
    link = f"https://ude.my/{OWNER_ID}"
    res = _results([Submission("Row 2", "Priya Sharma", link=link), Submission("Row 3", "Priya Sharma", link=link)],
                   official_fetcher)
    finalize_batch(res, job_id="j")
    for r in res:
        assert r.status == GENUINE
        assert r.duplicates[0]["category"] == "Duplicate submission"
    assert res[0].duplicates[0]["submissions"][0]["first"] is True


def test_shared_certificate_is_review_unless_identity_conflict(official_fetcher):
    data = udemy_certificate()
    subs = [Submission("a.jpg", "", file_name="a.jpg", file_bytes=data),
            Submission("b.jpg", "Someone", file_name="b.jpg", file_bytes=data)]
    res = _results(subs, official_fetcher)
    finalize_batch(res, job_id="j")
    assert all(r.duplicates and "identical file" in r.duplicates[0]["reason"] for r in res)
    assert res[0].duplicates[0]["category"] == "Needs review"


def test_pdf_and_png_of_the_same_certificate_are_visually_identical():
    from PIL import Image

    jpg = udemy_certificate()
    buf = io.BytesIO()
    Image.open(io.BytesIO(jpg)).save(buf, "PDF")
    a, b = extract("a.jpg", jpg).images[0], extract("b.pdf", buf.getvalue()).images[0]
    assert hash_distance(image_hash(a), image_hash(b)) <= 12
    other = extract("c.jpg", udemy_certificate(name="Rahul Verma")).images[0]
    from certverify.engine import visual_compare

    assert visual_compare(a, b, "")[0] == "identical"
    assert visual_compare(a, other, "")[0] == "different"  # same template, different student


def test_duplicates_across_batches(app, official_fetcher):
    service = app.extensions["jobs"]
    data = udemy_certificate(cid=OTHER_ID)
    first = service.submit(None, "files", "first", [Submission("x.jpg", "Rahul Verma", file_name="x.jpg",
                                                               file_bytes=data)], [])
    drain(service)
    second = service.submit(None, "files", "second", [Submission("renamed.jpg", "Anil Kumar",
                                                                 file_name="renamed.jpg", file_bytes=data)], [])
    drain(service)
    res = json.loads(app.extensions["db"].get_item(second, 0)["result"])
    assert res["status"] == FAKE  # issuer says Rahul Verma: clear identity conflict
    dup = res["duplicates"][0]
    assert dup["category"] == "Possible shared certificate"
    assert dup["submissions"][0]["job_id"] == first and dup["submissions"][0]["first"]
    assert app.extensions["db"].dashboard_counts(None)["duplicates"] >= 1


# ------------------------------------------------------------------ demo

@needs_ocr
def test_demo_data_shows_every_kind_of_result(app, admin):
    r = admin.post("/demo/load")
    job = job_id_from(r)
    run(app)
    db = app.extensions["db"]
    got = {i["source"]: i["auto_status"] for i in db.all_items(job)}
    assert got == demo.EXPECTED
    assert db.get_job(job)["is_demo"]
    assert b"DEMO" in admin.get(f"/jobs/{job}").data
    cats = {d["category"] for i in db.all_items(job) for d in json.loads(i["result"])["duplicates"]}
    assert "Possible shared certificate" in cats
    # The Coursera item says plainly, outside "Advanced details", that it needs manual review.
    coursera = next(i for i in db.all_items(job) if i["source"] == "Row 10")
    page = admin.get(f"/jobs/{job}/items/{coursera['idx']}").get_data(as_text=True)
    visible = page.split("Advanced details")[0]
    assert "Coursera verification currently requires manual review" in visible
    admin.post("/demo/delete")
    assert db.get_job(job) is None


def test_demo_fetcher_never_uses_the_network():
    f = demo.DemoFetcher()
    with pytest.raises(Exception):  # noqa: B017
        f.get("https://www.coursera.org/verify/X")
    assert f.get("https://udemy-certificate.s3.amazonaws.com/image/UC-UNKNOWN1.jpg").status == 403


# ------------------------------------------------------------------ backup / restore

def test_backup_and_restore_roundtrip(app, admin, tmp_path):
    admin.post("/check/single", data={"student_name": "Priya Sharma", "link": f"https://ude.my/{OWNER_ID}"})
    run(app)
    app.extensions["db"].set_settings({"institution_name": "Before"})
    zdata = admin.post("/backup/create").data
    assert zipfile.ZipFile(io.BytesIO(zdata)).namelist()[:2] == ["manifest.json", "database.sqlite3"]
    app.extensions["db"].set_settings({"institution_name": "After"})
    r = admin.post("/backup/restore", data={"backup": (io.BytesIO(zdata), "b.zip"), "confirm": "1"},
                   content_type="multipart/form-data")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert app.extensions["db"].get_settings()["institution_name"] == "Before"
    assert list((tmp_path / "backups").glob("before-restore-*.zip"))


def _tamper(zdata, change):
    src = zipfile.ZipFile(io.BytesIO(zdata))
    files = {n: src.read(n) for n in src.namelist()}
    change(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return out.getvalue()


def test_restore_rejects_damaged_or_foreign_backups(app):
    db = app.extensions["db"]
    good = B.create_backup(db, app.config["DATA_DIR"])
    B.inspect_backup(good)

    def flip(files):
        data = bytearray(files["database.sqlite3"])
        data[len(data) // 2] ^= 0xFF
        files["database.sqlite3"] = bytes(data)

    def extra(files):
        files["../evil.py"] = b"x"

    def no_admin(files):
        m = sqlite3.connect(":memory:")
        m.deserialize(B._rollback_header(files["database.sqlite3"]))
        m.execute("UPDATE users SET role='staff'")
        m.commit()
        files["database.sqlite3"] = m.serialize()
        manifest = json.loads(files["manifest.json"])
        import hashlib

        manifest["files"]["database.sqlite3"] = hashlib.sha256(files["database.sqlite3"]).hexdigest()
        files["manifest.json"] = json.dumps(manifest).encode()

    for change, message in [(flip, "checksum"), (extra, "unexpected file"), (no_admin, "administrator")]:
        with pytest.raises(B.BackupError, match=message):
            B.inspect_backup(_tamper(good, change))
    with pytest.raises(B.BackupError):
        B.inspect_backup(b"not a zip")


def test_old_database_is_migrated(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    Database(url)
    con = sqlite3.connect(tmp_path / "old.db")
    con.execute("ALTER TABLE jobs DROP COLUMN phase")
    con.execute("ALTER TABLE items DROP COLUMN image_hash")
    con.execute("UPDATE meta SET value='2'")
    con.commit()
    con.close()
    db = Database(url)
    assert db.schema_version() == 3
    db.create_job("a" * 32, None, "single", "t", [], [])
    assert db.get_job("a" * 32)["phase"] == "active"


# ------------------------------------------------------------------ small helpers

def test_zip_from_windows_with_backslashes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Uploads\\cert - Kavya Nair.jpg", udemy_certificate())
    subs, _ = collect_files([("u.zip", buf.getvalue())], 10, 10**8, 10**7)
    assert subs[0].file_name == "cert - Kavya Nair.jpg"
    assert subs[0].student_name == "Kavya Nair"


def test_unicode_names_survive_reports(app, admin):
    admin.post("/check/single", data={"student_name": "Zoë Fernandes Śrī", "link": f"https://ude.my/{OWNER_ID}"})
    run(app)
    job = app.extensions["db"].list_jobs(None)[0]["id"]
    assert "Zoë Fernandes Śrī".encode() in admin.get(f"/jobs/{job}/report.csv").data
    assert admin.get(f"/jobs/{job}/report.class.pdf").data.startswith(b"%PDF")
    r = admin.get(f"/jobs/{job}/items/0.pdf")
    assert r.headers["Content-Disposition"].isascii()


def test_diff_words_highlights_changes():
    assert diff_words("Priya Kumari Sharma", "Priya Sharma") == [("Priya", False), ("Kumari", True),
                                                                 ("Sharma", False)]
