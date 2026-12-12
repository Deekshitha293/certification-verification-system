"""NPTEL / SWAYAM and Coursera checks. Mocked only: never contacts NPTEL or Coursera."""

import pytest

from certverify.demo import nptel_like
from certverify.engine import Context, verify
from certverify.models import FAKE, GENUINE, REVIEW, Submission
from certverify.net import Response
from certverify.platforms import nptel
from tests.conftest import FakeFetcher

ROLL = "NPTEL23CS01S00001234"
OTHER_ROLL = "NPTEL23CS01S00009999"
URL = f"https://archive.nptel.ac.in/content/noc/NOC23/SEM2/Ecertificates/106/noc23-cs01/Course/{ROLL}.pdf"


@pytest.fixture(autouse=True)
def fast_and_isolated(monkeypatch):
    monkeypatch.setattr(nptel, "MIN_INTERVAL", 0)
    nptel.clear_cache()
    yield
    nptel.clear_cache()


def official_copy(name="Kavya Nair", roll=ROLL):
    return nptel_like(name, "Data Science for Engineers", roll, qr_url=URL, demo=False)


def fetcher_with(body=None, status=200, ctype="application/pdf", offline=False):
    responses = {} if body is None and status == 200 else {URL: Response(URL, status, ctype, body or b"")}
    return FakeFetcher(responses, offline=offline)


def check(sub, fetcher):
    return verify(sub, Context(fetcher))


def codes(r):
    return {f.code for f in r.findings}


# ---- parsing

def test_roll_number_and_course_code_parsing():
    assert nptel.find_rolls("Roll No: NPTEL23CS01S00001234 and nptel 20EE70S51380022") == [
        "NPTEL23CS01S00001234", "NPTEL20EE70S51380022"]
    assert nptel.course_code("Course: noc23-cs01") == "noc23-cs01"
    assert nptel.roll_matches_course(ROLL, "noc23-cs01") is True
    assert nptel.roll_matches_course(ROLL, "noc22-cs01") is False
    assert nptel.roll_matches_course(ROLL, "") is None
    rec = nptel.parse_text("This certificate is awarded to\nKAVYA NAIR\nfor successfully completing the course\n"
                           "Data Science for Engineers\nwith a consolidated score of 81 %\nJul-Oct 2023 (12 week)")
    assert (rec.name, rec.course, rec.date) == ("KAVYA NAIR", "Data Science for Engineers", "Jul-Oct 2023")
    assert nptel.score("with a consolidated score of 81 %") == "81"


def test_generic_nptel_links_are_not_certificate_links():
    assert not nptel.is_certificate_link("https://nptel.ac.in/noc")
    assert not nptel.is_certificate_link("https://nptel.ac.in/")
    assert nptel.is_certificate_link(URL)


# ---- verification

def test_genuine_when_nptel_serves_the_same_certificate():
    body = official_copy()
    r = check(Submission("Row 2", student_name="Kavya Nair", roll_number=ROLL, file_name="c.pdf", file_bytes=body),
              fetcher_with(body))
    assert r.status == GENUINE, r.findings
    assert {"OFFICIAL_FOUND", "ROLL_MATCH", "SAME_FILE", "OWNER_MATCH"} <= codes(r)
    assert r.certificate_id == ROLL and r.platform_key == "nptel"


def test_edited_name_is_fake_when_official_copy_differs():
    upload = nptel_like("Rahul Verma", "Data Science for Engineers", ROLL, qr_url=URL, demo=False)
    r = check(Submission("Row 3", student_name="Rahul Verma", file_name="c.pdf", file_bytes=upload),
              fetcher_with(official_copy()))
    assert r.status == FAKE
    assert "NAME_EDITED" in codes(r) or "OWNER_MISMATCH" in codes(r)


def test_qr_of_another_certificate_is_fake():
    upload = nptel_like("Kavya Nair", "Data Science for Engineers", OTHER_ROLL, qr_url=URL, demo=False)
    r = check(Submission("Row 4", student_name="Kavya Nair", file_name="c.pdf", file_bytes=upload),
              fetcher_with(official_copy()))
    assert r.status == FAKE
    assert "ROLL_EDITED" in codes(r)


@pytest.mark.parametrize("fetcher", [
    pytest.param(FakeFetcher(offline=True), id="nptel-offline"),
    pytest.param(FakeFetcher({URL: Response(URL, 404, "text/html", b"gone")}), id="not-found"),
    pytest.param(FakeFetcher({URL: Response(URL, 503, "text/html", b"busy")}), id="server-error"),
    pytest.param(FakeFetcher({URL: Response(URL, 200, "text/html", b"<html>Please log in</html>")}),
                 id="login-page"),
])
def test_never_fake_just_because_nptel_did_not_confirm(fetcher):
    body = official_copy()
    r = check(Submission("Row 5", student_name="Kavya Nair", file_name="c.pdf", file_bytes=body), fetcher)
    assert r.status == REVIEW, r.findings
    assert "nptel.ac.in/noc" in r.summary or "nptel" in r.summary.lower()


def test_without_a_certificate_link_it_asks_for_manual_check():
    body = nptel_like("Kavya Nair", "Data Science for Engineers", ROLL, demo=False)  # no QR code
    r = check(Submission("Row 6", student_name="Kavya Nair", file_name="c.pdf", file_bytes=body), FakeFetcher())
    assert r.status == REVIEW
    assert "NPTEL_MANUAL" in codes(r)
    assert r.certificate_id == ROLL


def test_lookalike_nptel_site_is_fake():
    r = check(Submission("Row 7", student_name="Kavya Nair",
                         link="https://nptel-certificate-verify.in/check?roll=" + ROLL), FakeFetcher())
    assert r.status == FAKE
    assert "FAKE_SITE" in codes(r)


def test_roll_number_entered_differs_from_certificate():
    body = official_copy()
    r = check(Submission("Row 8", student_name="Kavya Nair", roll_number=OTHER_ROLL, file_name="c.pdf",
                         file_bytes=body), fetcher_with(body))
    assert "ROLL_MISMATCH" in codes(r)
    assert r.status == REVIEW


def test_lookups_are_cached():
    body = official_copy()
    f = fetcher_with(body)
    sub = Submission("Row 9", student_name="Kavya Nair", file_name="c.pdf", file_bytes=body)
    check(sub, f)
    check(sub, f)
    assert f.calls.count(URL) == 1


# ---- Coursera: not validated yet, so never decided automatically

COURSERA = "https://www.coursera.org/verify/ABCDEF123456"


def coursera_page(name):
    html = (f'<html><head><meta property="og:title" content="{name}\'s Coursera Course Certificate">'
            "<title>Verify</title></head><body>Completed by someone</body></html>")
    return FakeFetcher({COURSERA: Response(COURSERA, 200, "text/html", html.encode())})


def test_coursera_match_still_needs_review_until_validated():
    r = check(Submission("Row 2", student_name="Priya Sharma", link=COURSERA), coursera_page("Priya Sharma"))
    assert r.status == REVIEW
    assert "UNVALIDATED" in codes(r)
    assert any("requires manual review" in f.message for f in r.findings)


def test_coursera_mismatch_is_not_called_fake_from_a_parsed_page():
    r = check(Submission("Row 3", student_name="Anil Kumar", link=COURSERA), coursera_page("Priya Sharma"))
    assert r.status == REVIEW
    assert "OWNER_MISMATCH" in codes(r)


def test_coursera_not_found_or_unreachable_is_review():
    gone = FakeFetcher({COURSERA: Response(COURSERA, 404, "text/html", b"")})
    assert check(Submission("Row 4", link=COURSERA), gone).status == REVIEW
    r = check(Submission("Row 5", link=COURSERA), FakeFetcher(offline=True))
    assert r.status == REVIEW
    assert any("requires manual review" in f.message for f in r.findings)
