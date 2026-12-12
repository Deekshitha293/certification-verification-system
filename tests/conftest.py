"""Shared fixtures: synthetic certificates and an offline fake of the internet."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from certverify.extract import tesseract_available
from certverify.net import FetchError, Response

OWNER_ID = "UC-21e13717-f6ea-4881-b11f-91097be76485"
OTHER_ID = "UC-3609d8b2-8b61-44af-8573-f1bebb1794e9"
OWNER = "Priya Sharma"
COURSE = "Python for Data Science"

needs_ocr = pytest.mark.skipif(not tesseract_available(), reason="tesseract is not installed")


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
                                            "https://udemy-verify.in/UC-21e13717"),
    })
