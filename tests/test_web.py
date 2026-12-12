import io
import re

import pytest
from openpyxl import load_workbook

from certverify import create_app
from tests.conftest import OWNER_ID


@pytest.fixture
def app(tmp_path, official_fetcher):
    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "RUN_JOBS_INLINE": True,
                      "DATABASE_PATH": str(tmp_path / "t.db"), "ACCESS_PASSWORD": ""})
    app.extensions["runner"].fetcher = official_fetcher
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def job_id_from(resp):
    return re.search(r"/jobs/([0-9a-f]{32})", resp.headers["Location"]).group(1)


def test_index_and_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200
    assert b"Form responses sheet" in r.data
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"


def test_single_link_check_and_reports(client):
    r = client.post("/check/single", data={"student_name": "Priya Sharma", "link": f"https://ude.my/{OWNER_ID}"})
    assert r.status_code == 302
    job = job_id_from(r)
    data = client.get(f"/api/jobs/{job}").get_json()
    assert data["job"]["status"] == "done"
    assert data["results"][0]["status"] == "GENUINE"

    xlsx = client.get(f"/jobs/{job}/report.xlsx")
    wb = load_workbook(io.BytesIO(xlsx.data))
    assert wb["Results"]["F2"].value == "Genuine"
    assert client.get(f"/jobs/{job}/report.pdf").data.startswith(b"%PDF")
    assert b"Genuine" in client.get(f"/jobs/{job}/report.csv").data
    assert client.get(f"/jobs/{job}/items/0").status_code == 200
    assert client.get(f"/jobs/{job}/items/0.pdf").data.startswith(b"%PDF")


def test_sheet_upload(client):
    csv = ("Name,Certificate link\nPriya Sharma,https://ude.my/" + OWNER_ID +
           "\nAnil Kumar,https://udemy-verify.in/UC-1\n").encode()
    r = client.post("/check/sheet", data={"sheet": (io.BytesIO(csv), "r.csv")}, content_type="multipart/form-data")
    results = client.get(f"/api/jobs/{job_id_from(r)}").get_json()["results"]
    assert [x["status"] for x in results] == ["GENUINE", "FAKE"]


def test_bad_inputs_are_friendly(client):
    r = client.post("/check/single", data={})
    assert r.status_code == 302
    r = client.post("/check/sheet", data={"sheet": (io.BytesIO(b"a,b\n1,2\n"), "r.csv")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert b"No column with certificate links" in r.data
    assert client.get("/jobs/notajob").status_code == 404
    assert client.get("/jobs/" + "0" * 32).status_code == 404


def test_csv_formula_injection_is_neutralised(client):
    csv = b"Name,Certificate link\n=HYPERLINK(\"x\"),https://example.org/c\n"
    r = client.post("/check/sheet", data={"sheet": (io.BytesIO(csv), "r.csv")}, content_type="multipart/form-data")
    out = client.get(f"/jobs/{job_id_from(r)}/report.csv").data.decode("utf-8-sig")
    assert "'=HYPERLINK" in out


def test_password_protection(tmp_path):
    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "DATABASE_PATH": str(tmp_path / "p.db"),
                      "ACCESS_PASSWORD": "s3cret"})
    c = app.test_client()
    assert c.get("/").status_code == 302
    assert c.get("/healthz").status_code == 200
    assert c.post("/login", data={"password": "nope"}).status_code == 200
    assert c.post("/login", data={"password": "s3cret"}).status_code == 302
    assert c.get("/").status_code == 200


def test_csrf_enforced(tmp_path):
    app = create_app({"TESTING": True, "DATABASE_PATH": str(tmp_path / "c.db"), "ACCESS_PASSWORD": ""})
    r = app.test_client().post("/check/single", data={"link": "https://ude.my/x"})
    assert r.status_code == 302 and "/check" not in r.headers["Location"]
