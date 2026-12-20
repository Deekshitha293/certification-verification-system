from certverify.engine import Context, finalize_batch, verify
from certverify.models import FAKE, GENUINE, REVIEW, Submission
from tests.conftest import COURSE, OTHER_ID, OWNER, OWNER_ID, FakeFetcher, needs_ocr, text_pdf, udemy_certificate


def run(sub, fetcher):
    return verify(sub, Context(fetcher))


def codes(result):
    return {f.code for f in result.findings}


# ---- link-only submissions (responses sheet)

def test_link_genuine_and_owned(official_fetcher):
    r = run(Submission("Row 2", student_name="Priya Sharma", link=f"https://ude.my/{OWNER_ID}"), official_fetcher)
    assert r.status == GENUINE, r.findings
    assert r.official.name == OWNER


def test_link_belongs_to_someone_else(official_fetcher):
    r = run(Submission("Row 3", student_name="Anil Kumar", link=f"https://ude.my/{OWNER_ID}"), official_fetcher)
    assert r.status == FAKE
    assert "OWNER_MISMATCH" in codes(r)


def test_link_with_invented_id(official_fetcher):
    r = run(Submission("Row 4", student_name="Priya Sharma",
                       link="https://www.udemy.com/certificate/UC-00000000-1111-2222-3333-444444444444/"),
            official_fetcher)
    assert r.status == FAKE
    assert "NOT_FOUND" in codes(r)


def test_fake_verification_site(official_fetcher):
    r = run(Submission("Row 5", student_name="Priya Sharma", link="https://udemy-certificate-verify.in/UC-1234"),
            official_fetcher)
    assert r.status == FAKE
    assert "FAKE_SITE" in codes(r)


def test_short_link_to_fake_site(official_fetcher):
    r = run(Submission("Row 6", link="https://bit.ly/fakecert"), official_fetcher)
    assert r.status == FAKE


def test_unknown_site_needs_review(official_fetcher):
    r = run(Submission("Row 7", link="https://randomportal.example/view/42"), official_fetcher)
    assert r.status == REVIEW


def test_no_link(official_fetcher):
    r = run(Submission("Row 8", student_name="Priya Sharma"), official_fetcher)
    assert r.status == REVIEW
    assert "NOTHING_SUBMITTED" in codes(r)


def test_issuer_unreachable_is_review_not_fake():
    r = run(Submission("Row 9", student_name="Priya Sharma", link=f"https://ude.my/{OWNER_ID}"),
            FakeFetcher(offline=True))
    assert r.status == REVIEW
    assert "UNAVAILABLE" in codes(r)


def test_manual_platform_is_review(official_fetcher):
    r = run(Submission("Row 10", link="https://www.credly.com/badges/0a1b2c3d-1111-2222-3333-444455556666"),
            official_fetcher)
    assert r.status == REVIEW
    assert "MANUAL_PLATFORM" in codes(r)


# ---- uploaded files

@needs_ocr
def test_uploaded_genuine_certificate(official_fetcher):
    r = run(Submission("cert.jpg", student_name="Priya Sharma", file_name="cert.jpg",
                       file_bytes=udemy_certificate()), official_fetcher)
    assert r.status == GENUINE, r.findings
    assert r.certificate_id == OWNER_ID


@needs_ocr
def test_uploaded_certificate_with_edited_name(official_fetcher):
    forged = udemy_certificate(name="Anil Kumar")
    r = run(Submission("forged.jpg", student_name="Anil Kumar", file_name="forged.jpg", file_bytes=forged),
            official_fetcher)
    assert r.status == FAKE
    assert "NAME_EDITED" in codes(r)


@needs_ocr
def test_uploaded_certificate_with_edited_course(official_fetcher):
    forged = udemy_certificate(course="Advanced Machine Learning Bootcamp")
    r = run(Submission("forged.jpg", file_name="forged.jpg", file_bytes=forged), official_fetcher)
    assert r.status == FAKE
    assert "COURSE_EDITED" in codes(r)


@needs_ocr
def test_recreated_text_pdf_with_real_id(official_fetcher):
    pdf = text_pdf(["udemy", f"Certificate no: {OWNER_ID}", "CERTIFICATE OF COMPLETION", COURSE,
                    "Instructors Jane Teacher", "Anil Kumar", "Date Oct. 16, 2023"])
    r = run(Submission("made.pdf", student_name="Anil Kumar", file_name="made.pdf", file_bytes=pdf),
            official_fetcher)
    assert r.status == FAKE
    assert {"TEXT_LAYER", "EDITED_WITH"} & codes(r)


def test_unreadable_file(official_fetcher):
    r = run(Submission("x.pdf", file_name="x.pdf", file_bytes=b"%PDF-1.4 garbage"), official_fetcher)
    assert r.status == REVIEW
    assert "UNREADABLE" in codes(r)


# ---- batch-level checks

def test_same_certificate_submitted_by_two_students(official_fetcher):
    ctx = Context(official_fetcher)
    a = verify(Submission("Row 2", student_name="Rahul Verma", link=f"https://ude.my/{OTHER_ID}"), ctx, 0)
    b = verify(Submission("Row 3", student_name="Kiran Rao", link=f"https://ude.my/{OTHER_ID}"), ctx, 1)
    finalize_batch([a, b])
    assert a.status == GENUINE
    assert b.status == FAKE
    assert "DUPLICATE" in codes(a) and "DUPLICATE" in codes(b)
