import io
import re

import pytest
from openpyxl import load_workbook
from werkzeug.security import generate_password_hash

from certverify import create_app
from certverify.jobs import drain
from tests.conftest import OWNER_ID, udemy_certificate

PASSWORD = "correct-horse-battery"


@pytest.fixture
def app(tmp_path, official_fetcher):
    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "DATA_DIR": str(tmp_path),
                      "SECRET_KEY": "test"}, start_worker=False)
    app.extensions["jobs"].fetcher = official_fetcher
    db = app.extensions["db"]
    db.create_user("admin@college.edu", "Admin Teacher", generate_password_hash(PASSWORD), "admin")
    db.create_user("staff@college.edu", "Staff Teacher", generate_password_hash(PASSWORD), "staff")
    db.create_user("other@college.edu", "Other Teacher", generate_password_hash(PASSWORD), "staff")
    return app


def login(client, email="staff@college.edu", password=PASSWORD):
    return client.post("/login", data={"email": email, "password": password})


@pytest.fixture
def client(app):
    c = app.test_client()
    assert login(c).status_code == 302
    return c


def job_id_from(resp):
    return re.search(r"/jobs/([0-9a-f]{32})", resp.headers["Location"]).group(1)


def run_jobs(app):
    drain(app.extensions["jobs"])


def test_index_and_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200
    assert b"New batch" in r.data and b"Pending reviews" in r.data
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"


def test_single_link_check_and_reports(app, client):
    r = client.post("/check/single", data={"student_name": "Priya Sharma", "link": f"https://ude.my/{OWNER_ID}"})
    job = job_id_from(r)
    assert client.get(f"/api/jobs/{job}").get_json()["job"]["status"] == "queued"
    run_jobs(app)
    data = client.get(f"/api/jobs/{job}").get_json()
    assert data["job"]["status"] == "done"
    assert data["results"][0]["status"] == "GENUINE"

    wb = load_workbook(io.BytesIO(client.get(f"/jobs/{job}/report.xlsx").data))
    assert wb.sheetnames == ["Students", "Summary"]
    header = [c.value for c in wb["Students"][1]]
    assert header == ["#", "USN / Roll no.", "Student name", "Email", "Platform", "Course", "Certificate ID",
                      "Status", "Reason", "Decided by", "Verification link"]
    row = {h: wb["Students"].cell(2, i + 1).value for i, h in enumerate(header)}
    assert row["Status"] == "Genuine" and row["Student name"] == "Priya Sharma" and row["Decided by"] == "Automatic"
    assert client.get(f"/jobs/{job}/report.pdf").data.startswith(b"%PDF")
    # only the Excel sheet and the summary PDF exist
    for gone in ("report.csv", "report.class.pdf", "package.zip"):
        assert client.get(f"/jobs/{job}/{gone}").status_code == 404
    assert client.get(f"/jobs/{job}/items/0").status_code == 200
    assert client.get(f"/jobs/{job}/items/0.pdf").data.startswith(b"%PDF")


def test_uploaded_file_is_stored_and_previewed(app, client):
    r = client.post("/check/single", data={"student_name": "Priya Sharma",
                                            "certificate": (io.BytesIO(udemy_certificate()), "cert.jpg")},
                    content_type="multipart/form-data")
    job = job_id_from(r)
    run_jobs(app)
    assert client.get(f"/jobs/{job}/items/0/preview.png").data.startswith(b"\x89PNG")
    assert client.get(f"/jobs/{job}/items/0/official.jpg").status_code == 200
    original = client.get(f"/jobs/{job}/items/0/original")
    assert original.headers["Content-Disposition"].startswith("attachment")


def test_sheet_upload(app, client):
    csv = ("Name,Certificate link\nPriya Sharma,https://ude.my/" + OWNER_ID +
           "\nAnil Kumar,https://udemy-verify.in/UC-1\n").encode()
    r = client.post("/check/sheet", data={"sheet": (io.BytesIO(csv), "r.csv")}, content_type="multipart/form-data")
    run_jobs(app)
    results = client.get(f"/api/jobs/{job_id_from(r)}").get_json()["results"]
    assert [x["status"] for x in results] == ["GENUINE", "FAKE"]


def test_teacher_review_overrides_and_is_reported(app, client):
    csv = b"Name,Certificate link\nMeena Iyer,https://randomportal.example/view/42\n"
    job = job_id_from(client.post("/check/sheet", data={"sheet": (io.BytesIO(csv), "r.csv")},
                                  content_type="multipart/form-data"))
    run_jobs(app)
    assert client.get(f"/api/jobs/{job}").get_json()["results"][0]["status"] == "REVIEW"
    client.post(f"/jobs/{job}/items/0/review", data={"decision": "FAKE", "note": "Portal is not an issuer"})
    item = client.get(f"/api/jobs/{job}").get_json()["results"][0]
    assert item["status"] == "FAKE" and item["auto_status"] == "REVIEW" and item["reviewed_by"] == "Staff Teacher"
    wb = load_workbook(io.BytesIO(client.get(f"/jobs/{job}/report.xlsx").data))
    cells = [c.value for c in wb["Students"][2]]
    assert "Fake" in cells and "Portal is not an issuer" in cells and "Teacher (Staff Teacher)" in cells


def test_override_of_automatic_verdict_needs_reason(app, client):
    job = job_id_from(client.post("/check/single", data={"link": "https://udemy-verify.in/UC-1"}))
    run_jobs(app)
    client.post(f"/jobs/{job}/items/0/review", data={"decision": "GENUINE", "note": ""})
    assert client.get(f"/api/jobs/{job}").get_json()["results"][0]["review_status"] is None


def test_recheck_after_platform_was_unreachable(app, client):
    from tests.conftest import FakeFetcher

    good = app.extensions["jobs"].fetcher
    app.extensions["jobs"].fetcher = FakeFetcher(offline=True)
    job = job_id_from(client.post("/check/single", data={"student_name": "Priya Sharma",
                                                          "link": f"https://ude.my/{OWNER_ID}"}))
    run_jobs(app)
    assert client.get(f"/api/jobs/{job}").get_json()["results"][0]["status"] == "REVIEW"
    app.extensions["jobs"].fetcher = good
    client.post(f"/jobs/{job}/recheck")
    run_jobs(app)
    assert client.get(f"/api/jobs/{job}").get_json()["results"][0]["status"] == "GENUINE"


def test_staff_cannot_see_other_staff_batches_but_admin_can(app, client):
    job = job_id_from(client.post("/check/single", data={"link": f"https://ude.my/{OWNER_ID}"}))
    other = app.test_client()
    login(other, "other@college.edu")
    assert other.get(f"/jobs/{job}").status_code == 404
    assert other.get(f"/api/jobs/{job}").status_code == 404
    assert other.get(f"/jobs/{job}/report.xlsx").status_code == 404
    admin = app.test_client()
    login(admin, "admin@college.edu")
    assert admin.get(f"/jobs/{job}").status_code == 200


def test_delete_batch_removes_files(app, client, tmp_path):
    job = job_id_from(client.post("/check/single", data={
        "certificate": (io.BytesIO(udemy_certificate()), "c.jpg")}, content_type="multipart/form-data"))
    run_jobs(app)
    assert (tmp_path / "uploads" / job).is_dir()
    assert b"cannot be undone" in client.get(f"/jobs/{job}/delete").data
    client.post(f"/jobs/{job}/delete", data={"what": "all"})  # no confirmation tick: nothing happens
    assert (tmp_path / "uploads" / job).is_dir()
    client.post(f"/jobs/{job}/delete", data={"what": "all", "confirm": "1"})
    assert not (tmp_path / "uploads" / job).exists()
    assert client.get(f"/jobs/{job}").status_code == 404


def test_bad_inputs_are_friendly(client):
    assert client.post("/check/single", data={}).status_code == 302
    r = client.post("/check/sheet", data={"sheet": (io.BytesIO(b"a,b\n1,2\n"), "r.csv")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"No column with certificate links" in r.data
    assert client.get("/jobs/notajob").status_code == 404
    assert client.get("/jobs/" + "0" * 32).status_code == 404


def test_csv_formula_injection_is_neutralised(app, client):
    csv = b"Name,Certificate link\n=HYPERLINK(\"x\"),https://example.org/c\n"
    job = job_id_from(client.post("/check/sheet", data={"sheet": (io.BytesIO(csv), "r.csv")},
                                  content_type="multipart/form-data"))
    run_jobs(app)
    wb = load_workbook(io.BytesIO(client.get(f"/jobs/{job}/report.xlsx").data))
    assert "'=HYPERLINK(\"x\")" in [c.value for c in wb["Students"][2]]


def test_csrf_enforced(tmp_path):
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t"}, start_worker=False)
    r = app.test_client().post("/login", data={"email": "a@b.c", "password": "x"})
    assert r.status_code == 302 and "/login" not in r.headers["Location"]


def test_pdf_reason_is_cut_at_a_word_boundary():
    from certverify.reports import _shorten

    text = "Ask the student to upload the certificate itself: the PDF downloaded from the course " * 4
    short = _shorten(text, 100)
    assert len(short) <= 101 and short.endswith("…") and not short[:-1].endswith(" ")
    assert text.startswith(short[:-1])
    assert _shorten("short text") == "short text"
