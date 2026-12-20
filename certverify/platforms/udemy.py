"""Udemy.

Every Udemy certificate has an id like UC-1a2b3c4d-.... Udemy publishes the
official certificate as an image and PDF at
https://udemy-certificate.s3.amazonaws.com/{image,pdf}/<id>.{jpg,pdf}.
A real id returns the file; an invented id returns 403/404. The official image
is read with OCR to get the student's name, course and date, which are then
compared with what the student submitted.

Genuine Udemy PDFs contain only an image (no selectable text).
"""

from __future__ import annotations

import re
from collections import Counter
from itertools import product

import cv2
import numpy as np

from ..extract import ocr, scale_to_width
from ..models import Record
from ..net import Fetcher, FetchError
from . import FOUND, NOT_FOUND, UNAVAILABLE, Lookup

IMAGE_URL = "https://udemy-certificate.s3.amazonaws.com/image/{}.jpg"
PDF_URL = "https://udemy-certificate.s3.amazonaws.com/pdf/{}.pdf"
PAGE_URL = "https://www.udemy.com/certificate/{}/"

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_RAW_ID_RE = re.compile(r"U\s?C\s?-\s?([0-9A-Za-z|!\s-]{30,48})")
# Characters Tesseract commonly confuses with hex digits.
_OCR_FIX = str.maketrans({"i": "1", "l": "1", "I": "1", "|": "1", "!": "1", "o": "0", "O": "0",
                          "t": "f", "s": "5", "S": "5", "g": "9", "B": "8", "z": "2", "Z": "2"})
_AMBIGUOUS = {"c": "e", "e": "c", "1": "f", "f": "1", "8": "6", "6": "8", "b": "6"}


def _clean_uuid(raw: str) -> str:
    s = re.sub(r"\s+", "", raw).translate(_OCR_FIX).lower()
    s = re.sub(r"-+", "-", s).strip("-")
    m = re.match(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", s)
    return m.group(1) if m else ""


def candidate_ids(*texts: str) -> list[tuple[str, int]]:
    """Certificate ids read from OCR text, most frequent first: [(id, votes)]."""
    votes: Counter[str] = Counter()
    for text in texts:
        for m in _RAW_ID_RE.finditer(text or ""):
            cid = _clean_uuid(m.group(1))
            if cid:
                votes["UC-" + cid] += 1
    return votes.most_common()


def ambiguous_variants(cid: str, limit: int = 16) -> list[str]:
    """Alternative readings for characters OCR often confuses (c/e, 1/f, 6/8)."""
    body = cid[3:]
    positions = [i for i, ch in enumerate(body) if ch in _AMBIGUOUS][:4]
    variants = []
    for choice in product([False, True], repeat=len(positions)):
        chars = list(body)
        for pos, swap in zip(positions, choice, strict=True):
            if swap:
                chars[pos] = _AMBIGUOUS[chars[pos]]
        v = "UC-" + "".join(chars)
        if v != cid:
            variants.append(v)
        if len(variants) >= limit:
            break
    return variants


def read_header_ids(image: np.ndarray) -> str:
    """OCR the top-right corner where Udemy prints the id, enlarged for accuracy."""
    h, w = image.shape[:2]
    crop = image[int(0.05 * h):int(0.18 * h), int(0.5 * w):w]
    if crop.size == 0:
        return ""
    crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    return ocr(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), psm=6)


def parse_text(text: str) -> Record:
    """Pull name / course / date out of Udemy certificate text."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    rec = Record()
    start = next((i for i, ln in enumerate(lines) if "CERTIFICATE OF COMPLETION" in ln.upper()), None)
    if start is not None:
        course = []
        for ln in lines[start + 1:]:
            if ln.lower().startswith("instructor"):
                break
            course.append(ln)
            if len(course) == 4:
                break
        rec.course = " ".join(course)
    for i, ln in enumerate(lines):
        m = re.match(r"^Date\s+(.+)$", ln)
        if m and i > 0:
            rec.date = m.group(1).strip()
            prev = lines[i - 1]
            if not prev.lower().startswith(("instructor", "certificate", "reference")):
                rec.name = prev
            break
    return rec


def _read_official(image: np.ndarray) -> Record:
    page = scale_to_width(image, 2000)
    rec = parse_text(ocr(page, psm=4))
    h, w = image.shape[:2]
    if (not rec.name or not rec.course) and 1.2 < w / h < 1.5:  # standard landscape layout
        if not rec.name:
            crop = image[int(0.77 * h):int(0.87 * h), int(0.03 * w):int(0.8 * w)]
            rec.name = ocr(crop, psm=7).strip()
        if not rec.course:
            crop = image[int(0.28 * h):int(0.50 * h), int(0.03 * w):int(0.8 * w)]
            rec.course = " ".join(ocr(crop, psm=6).split())
    return rec


def lookup(fetcher: Fetcher, cid: str) -> Lookup:
    page_url = PAGE_URL.format(cid)
    try:
        resp = fetcher.get(IMAGE_URL.format(cid))
    except FetchError:
        return Lookup(UNAVAILABLE, url=page_url, detail="Udemy could not be reached right now.")
    if resp.status in (403, 404):
        return Lookup(NOT_FOUND, url=page_url, detail="Udemy has no certificate with this id.")
    if resp.status != 200 or not resp.content_type.startswith("image"):
        return Lookup(UNAVAILABLE, url=page_url, detail=f"Udemy answered with HTTP {resp.status}.")
    image = cv2.imdecode(np.frombuffer(resp.body, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return Lookup(UNAVAILABLE, url=page_url, detail="Udemy's certificate image could not be read.")
    return Lookup(FOUND, _read_official(image), url=page_url, image=image)


def exists(fetcher: Fetcher, cid: str) -> bool | None:
    """Cheap existence check (HEAD) used to pick between OCR readings."""
    try:
        resp = fetcher.get(IMAGE_URL.format(cid), method="HEAD")
    except FetchError:
        return None
    if resp.status == 200:
        return True
    if resp.status in (403, 404):
        return False
    return None


def official_pdf(fetcher: Fetcher, cid: str) -> bytes | None:
    try:
        resp = fetcher.get(PDF_URL.format(cid))
    except FetchError:
        return None
    return resp.body if resp.status == 200 else None
