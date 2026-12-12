"""Demo mode: a synthetic batch that shows every kind of result.

Everything here is made up: the students, the certificates and the "official"
copies. Every certificate carries a red "SYNTHETIC DEMO" banner, every demo
batch is flagged `is_demo` and labelled DEMO on screen, and demo batches never
contact the internet: a DemoFetcher serves the synthetic official copies.
"Delete all demo data" removes them completely.
"""

from __future__ import annotations

import io
from functools import cache

import cv2
from PIL import Image, ImageDraw, ImageFont

from .models import Submission
from .net import FetchError, Response

DEMO_TITLE = "DEMO - 6th Sem AIML - Online course certificates (synthetic sample)"
DEMO_CLASS = "DEMO class (synthetic)"
BANNER = "SYNTHETIC DEMO - NOT A REAL CERTIFICATE"

UDEMY_IMAGE = "https://udemy-certificate.s3.amazonaws.com/image/{}.jpg"
NPTEL_PDF = ("https://archive.nptel.ac.in/content/noc/NOC23/SEM2/Ecertificates/106/noc23-cs01/Course/"
             "{}.pdf")


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _banner(d: ImageDraw.ImageDraw, width: int) -> None:
    d.rectangle((0, 0, width, 58), fill=(200, 30, 30))
    d.text((24, 12), BANNER, font=_font(30), fill=(255, 255, 255))


def udemy_like(name: str, course: str, cid: str, fmt: str = "JPEG", demo: bool = True) -> bytes:
    """A certificate laid out like Udemy's (1600x1190)."""
    img = Image.new("RGB", (1600, 1190), (247, 248, 250))
    d = ImageDraw.Draw(img)
    if demo:
        _banner(d, 1600)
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


def _qr_png(text: str) -> bytes:
    qr = cv2.QRCodeEncoder.create().encode(text)
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    qr = cv2.copyMakeBorder(qr, 32, 32, 32, 32, cv2.BORDER_CONSTANT, value=255)
    ok, png = cv2.imencode(".png", qr)
    return png.tobytes()


def nptel_like(name: str, course: str, roll: str, code: str = "noc23-cs01", score: int = 78,
               qr_url: str = "", demo: bool = True) -> bytes:
    """A typed PDF laid out like an NPTEL e-certificate, with a QR code."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    w, h = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(w, h))
    c.setTitle("NPTEL e-certificate (synthetic demo)")
    if demo:
        c.setFillColorRGB(0.78, 0.12, 0.12)
        c.rect(0, h - 34, w, 34, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 16)
        c.drawString(20, h - 24, BANNER)
    c.setFillColorRGB(0, 0, 0)
    lines = [("Helvetica-Bold", 26, "NPTEL Online Certification"),
             ("Helvetica", 13, "(Funded by the MoE, Govt. of India)"),
             ("Helvetica", 15, "This certificate is awarded to"),
             ("Helvetica-Bold", 24, name.upper()),
             ("Helvetica", 15, "for successfully completing the course"),
             ("Helvetica-Bold", 20, course),
             ("Helvetica", 14, f"with a consolidated score of {score} %"),
             ("Helvetica", 12, "Online Assignments 20/25   Proctored Exam 58/75"),
             ("Helvetica", 12, "Jul-Oct 2023 (12 week course)"),
             ("Helvetica", 11, f"Roll No: {roll}"),
             ("Helvetica", 11, f"Course code: {code}"),
             ("Helvetica", 9, "To validate and check scores: https://nptel.ac.in/noc")]
    y = h - 90
    for font, size, text in lines:
        c.setFont(font, size)
        c.drawCentredString(w / 2, y, text)
        y -= size + 16
    if qr_url:
        c.drawImage(ImageReader(io.BytesIO(_qr_png(qr_url))), w - 150, 40, 110, 110)
    c.save()
    return buf.getvalue()


def _jpeg_to_png(data: bytes) -> bytes:
    buf = io.BytesIO()
    Image.open(io.BytesIO(data)).save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- the demo batch
# Official records held by the synthetic "issuer".
_UDEMY = {
    "UC-DEMO0001": ("Asha Verma", "Python for Data Science"),
    "UC-DEMO0002": ("Kiran Rao", "Machine Learning Basics"),
    "UC-DEMO0005": ("Lakshmi Iyer", "Deep Learning with PyTorch"),
}
_NPTEL = {
    "NPTEL23CS01S99990001": ("Vikram Singh", "Programming in Java"),
}


@cache
def _official_udemy(cid: str) -> bytes:
    name, course = _UDEMY[cid]
    return udemy_like(name, course, cid)


@cache
def _official_nptel(roll: str) -> bytes:
    name, course = _NPTEL[roll]
    return nptel_like(name, course, roll, qr_url=NPTEL_PDF.format(roll))


def submissions() -> list[Submission]:
    asha = _official_udemy("UC-DEMO0001")
    vikram = _official_nptel("NPTEL23CS01S99990001")
    return [
        Submission("Row 2", "Asha Verma", "asha.demo@example.invalid", "DEMO-01", "Python for Data Science",
                   "https://ude.my/UC-DEMO0001", "asha-udemy.jpg", asha),
        Submission("Row 3", "Rahul Nair", "rahul.demo@example.invalid", "DEMO-02", "Machine Learning Basics",
                   "https://ude.my/UC-DEMO0002", "rahul-udemy.jpg",
                   udemy_like("Rahul Nair", "Machine Learning Basics", "UC-DEMO0002")),
        Submission("Row 4", "Meera Iyer", "meera.demo@example.invalid", "DEMO-03", "Web Development",
                   "https://udemy-certificate-verify.in/UC-DEMO0003"),
        Submission("Row 5", "Arjun Das", "arjun.demo@example.invalid", "DEMO-04", "Cloud Foundations",
                   "https://www.credly.com/badges/00000000-0000-4000-8000-000000000000"),
        Submission("Row 6", "Sneha Pillai", "sneha.demo@example.invalid", "DEMO-05", "Python for Data Science",
                   "https://ude.my/UC-DEMO0001", "sneha-udemy.jpg", asha),
        Submission("Row 7", "Asha Verma", "asha.demo@example.invalid", "DEMO-01", "Python for Data Science",
                   "https://ude.my/UC-DEMO0001", "asha-udemy-again.png", _jpeg_to_png(asha)),
        Submission("Row 8", "Vikram Singh", "vikram.demo@example.invalid", "NPTEL23CS01S99990001",
                   "Programming in Java", "", "vikram-nptel.pdf", vikram),
        Submission("Row 9", "Divya Menon", "divya.demo@example.invalid", "NPTEL23CS01S99990002",
                   "Programming in Java", "", "divya-nptel.pdf",
                   nptel_like("Divya Menon", "Programming in Java", "NPTEL23CS01S99990002",
                              qr_url=NPTEL_PDF.format("NPTEL23CS01S99990001"))),
        Submission("Row 10", "Neha Joshi", "neha.demo@example.invalid", "DEMO-09", "Data Visualization",
                   "https://www.coursera.org/verify/DEMO0000COUR"),
        Submission("Row 11", "Karan Patel", "karan.demo@example.invalid", "DEMO-10", "Java Masterclass",
                   "https://ude.my/UC-DEMO0404"),
        Submission("Udemy certificate - Pooja Rao.jpg", "Pooja Rao", "", "", "", "",
                   "Udemy certificate - Pooja Rao.jpg",
                   udemy_like("Lakshmi Iyer", "Deep Learning with PyTorch", "UC-DEMO0005"),
                   name_from_filename=True),
        Submission("Row 12", "Farhan Ali", "farhan.demo@example.invalid", "DEMO-12", "Excel Skills", "",
                   "farhan-certificate.png", _plain_certificate("Farhan Ali")),
    ]


EXPECTED = {  # what each demo row is meant to show (also used by the tests)
    "Row 2": "GENUINE", "Row 3": "FAKE", "Row 4": "FAKE", "Row 5": "REVIEW", "Row 6": "FAKE",
    "Row 7": "GENUINE", "Row 8": "GENUINE", "Row 9": "FAKE", "Row 10": "REVIEW", "Row 11": "FAKE",
    "Udemy certificate - Pooja Rao.jpg": "REVIEW", "Row 12": "REVIEW",
}


def _plain_certificate(name: str) -> bytes:
    img = Image.new("RGB", (1400, 990), (255, 255, 255))
    d = ImageDraw.Draw(img)
    _banner(d, 1400)
    d.text((120, 260), "Certificate of Achievement", font=_font(60), fill=(20, 20, 80))
    d.text((120, 420), "presented to", font=_font(30), fill=(60, 60, 60))
    d.text((120, 480), name, font=_font(64), fill=(0, 0, 0))
    d.text((120, 640), "for completing Excel Skills", font=_font(32), fill=(60, 60, 60))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class DemoFetcher:
    """Pretends to be the issuers for demo ids only. Never touches the network."""

    enabled = True

    def get(self, url: str, follow_redirects: bool = True, method: str = "GET") -> Response:
        for cid in _UDEMY:
            if url == UDEMY_IMAGE.format(cid):
                body = b"" if method == "HEAD" else _official_udemy(cid)
                return Response(url, 200, "image/jpeg", body)
        for roll in _NPTEL:
            if url == NPTEL_PDF.format(roll):
                body = b"" if method == "HEAD" else _official_nptel(roll)
                return Response(url, 200, "application/pdf", body)
        if url.startswith("https://udemy-certificate.s3.amazonaws.com/"):
            return Response(url, 403, "application/xml", b"<Error>AccessDenied</Error>")
        if "nptel.ac.in" in url:
            return Response(url, 404, "text/html", b"not found")
        raise FetchError("demo mode: not available offline")

    def resolve_redirects(self, url: str) -> list[str]:
        return [url]


__all__ = ["DEMO_TITLE", "DEMO_CLASS", "DemoFetcher", "EXPECTED", "submissions", "udemy_like", "nptel_like"]
