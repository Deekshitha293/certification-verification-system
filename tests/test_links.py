import pytest

from certverify import links as L


@pytest.mark.parametrize("url,platform,cid", [
    ("https://ude.my/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485", "udemy", "UC-9fe0a1b2-f6ea-4881-b11f-91097be76485"),
    ("ude.my/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485", "udemy", "UC-9fe0a1b2-f6ea-4881-b11f-91097be76485"),
    ("https://www.udemy.com/certificate/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485/", "udemy",
     "UC-9fe0a1b2-f6ea-4881-b11f-91097be76485"),
    ("https://www.coursera.org/verify/abcd1234efgh", "coursera", "ABCD1234EFGH"),
    ("https://coursera.org/verify/specialization/XYZ987654321", "coursera", "XYZ987654321"),
    ("https://www.coursera.org/account/accomplishments/verify/QWERTY123456", "coursera", "QWERTY123456"),
    ("https://www.linkedin.com/learning/certificates/0123456789abcdef0123456789", "linkedin",
     "0123456789abcdef0123456789"),
])
def test_official_links(url, platform, cid):
    info = L.classify(url)
    assert info.kind == L.OFFICIAL
    assert info.platform == platform
    assert info.certificate_id == cid


@pytest.mark.parametrize("url", [
    "https://udemy-certificates.in/verify/UC-9fe0a1b2",
    "https://www.udemy.com.verify-now.xyz/certificate/UC-1",
    "https://c0ursera-verify.net/verify/ABC",
    "https://courseera.org/verify/ABCD1234",
    "https://mycerts.site/udemy/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485",
    "https://xn--udmy-hra.com/cert",
    "http://203.0.113.5/certificate",
])
def test_fake_sites(url):
    assert L.classify(url).kind == L.LOOKALIKE


def test_other_kinds():
    assert L.classify("https://bit.ly/abc").kind == L.SHORTENER
    assert L.classify("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOp/view").kind == L.CLOUD_FILE
    assert L.google_drive_file_id("https://drive.google.com/open?id=1AbCdEfGhIjKlMnOp") == "1AbCdEfGhIjKlMnOp"
    assert L.classify("https://example.com/whatever").kind == L.UNKNOWN
    assert L.classify("not a link").kind == L.INVALID


def test_short_brand_not_matched_inside_words():
    # "edx" must not flag unrelated domains such as "redxsolutions.com"
    assert L.classify("https://redxsolutions.com/a").kind == L.UNKNOWN


def test_extract_urls_from_text():
    text = "Verify at coursera.org/verify/ABCD1234EFGH\nCertificate url: ude.my/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485"
    urls = L.extract_urls(text)
    assert "https://coursera.org/verify/ABCD1234EFGH" in urls
    assert "https://ude.my/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485" in urls
