"""Shared fixtures: synthetic certificates and an offline fake of the internet."""

from __future__ import annotations

import io
import os
import secrets

import pytest
from PIL import Image, ImageDraw, ImageFont

from certverify.extract import tesseract_available
from certverify.net import FetchError, Response

OWNER_ID = "UC-9fe0a1b2-f6ea-4881-b11f-91097be76485"
OTHER_ID = "UC-7c0de5a1-8b61-44af-8573-f1bebb1794e9"
OWNER = "Priya Sharma"
COURSE = "Python for Data Science"

needs_ocr = pytest.mark.skipif(not tesseract_available(), reason="tesseract is not installed")

# Run the suite against PostgreSQL by pointing TEST_DATABASE_URL at a server's maintenance
# database, e.g. postgresql+psycopg://postgres@127.0.0.1:5433/postgres. Every test then gets
# its own fresh, empty database (dropped afterwards). Without it, tests use SQLite files.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
ON_POSTGRES = TEST_DATABASE_URL.startswith("postgresql")


class _Databases:
    """Creates throw-away databases for one test (SQLite file or PostgreSQL database)."""

    def __init__(self, tmp_path) -> None:  # noqa: ANN001
        self.tmp_path = tmp_path
        self.created: list[str] = []

    def new(self, name: str = "t") -> str:
        if not ON_POSTGRES:
            return f"sqlite:///{self.tmp_path / (name + '.db')}"
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        db_name = f"cvtest_{secrets.token_hex(6)}"
        admin = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{db_name}" TEMPLATE template0 ENCODING \'UTF8\''))
        admin.dispose()
        self.created.append(db_name)
        return make_url(TEST_DATABASE_URL).set(database=db_name).render_as_string(hide_password=False)

    def drop_all(self) -> None:
        if not self.created:
            return
        from sqlalchemy import create_engine, text

        admin = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            for db_name in self.created:
                c.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def databases(tmp_path):
    dbs = _Databases(tmp_path)
    yield dbs
    dbs.drop_all()


@pytest.fixture(autouse=True)
def database_url(databases, monkeypatch, request) -> str:
    """The app's DATABASE_URL for this test (create_app reads it from the environment)."""
    if request.node.get_closest_marker("sqlite_only") and ON_POSTGRES:
        pytest.skip("SQLite-specific test")
    url = databases.new("certverify") if ON_POSTGRES else ""
    if url:
        monkeypatch.setenv("DATABASE_URL", url)
    else:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    return url


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def udemy_certificate(name: str = OWNER, course: str = COURSE, cid: str = OWNER_ID,
                      fmt: str = "JPEG") -> bytes:
    """A certificate laid out like Udemy's (1600x1190)."""
    img = Image.new("RGB", (1600, 1190), (247, 248, 250))
    d = ImageDraw.Draw(img)
    d.text((96, 110), "udemy", font=_font(80), fill=(20, 20, 20))
    d.text((900, 100), f"Certificate no: {cid}", font=_font(22), fill=(90, 90, 90))
    d.text((900, 132), f"Certificate url: ude.my/{cid}", font=_font(22), fill=(90, 90, 90))
    d.text((1250, 164), "Reference Number: 0004", font=_font(22), fill=(90, 90, 90))
    d.text((96, 305), "CERTIFICATE OF COMPLETION", font=_font(28), fill=(100, 100, 100))
    d.text((96, 380), course, font=_font(76), fill=(25, 25, 25))
    d.text((96, 600), "Instructors  Jane Teacher", font=_font(28), fill=(25, 25, 25))
    d.text((96, 950), name, font=_font(70), fill=(25, 25, 25))
    d.text((96, 1050), "Date  Oct. 16, 2023", font=_font(28), fill=(25, 25, 25))
    d.text((96, 1090), "Length  11 total hours", font=_font(28), fill=(25, 25, 25))
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def text_pdf(lines: list[str], producer: str = "Canva") -> bytes:
    """A typed (editable-text) PDF, like a certificate re-created in an editor."""
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(letter))
    c.setProducer(producer)
    y = 520
    for line in lines:
        c.setFont("Helvetica", 20)
        c.drawString(60, y, line)
        y -= 40
    c.save()
    return buf.getvalue()


class FakeFetcher:
    """Serves canned responses; anything unknown behaves like Udemy's S3 (403)."""

    def __init__(self, responses: dict[str, Response] | None = None, offline: bool = False) -> None:
        self.enabled = True
        self.responses = responses or {}
        self.offline = offline
        self.calls: list[str] = []

    def get(self, url: str, follow_redirects: bool = True, method: str = "GET") -> Response:
        self.calls.append(url)
        if self.offline:
            raise FetchError("offline")
        if url in self.responses:
            r = self.responses[url]
            return Response(r.url, r.status, r.content_type, b"" if method == "HEAD" else r.body, r.location)
        return Response(url, 403, "application/xml", b"<Error>AccessDenied</Error>")

    def resolve_redirects(self, url: str) -> list[str]:
        chain = [url]
        while url in self.responses and self.responses[url].location:
            url = self.responses[url].location
            chain.append(url)
        return chain


def udemy_image_url(cid: str) -> str:
    return f"https://udemy-certificate.s3.amazonaws.com/image/{cid}.jpg"


@pytest.fixture
def official_fetcher() -> FakeFetcher:
    return FakeFetcher({
        udemy_image_url(OWNER_ID): Response(udemy_image_url(OWNER_ID), 200, "image/jpeg", udemy_certificate()),
        udemy_image_url(OTHER_ID): Response(udemy_image_url(OTHER_ID), 200, "image/jpeg",
                                            udemy_certificate(name="Rahul Verma", course="Java Masterclass",
                                                              cid=OTHER_ID)),
        "https://bit.ly/fakecert": Response("https://bit.ly/fakecert", 301, "", b"",
                                            "https://udemy-verify.in/UC-9fe0a1b2"),
    })
