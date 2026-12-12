"""Coursera.

Coursera certificates carry a code (e.g. ABCD1234EFGH) and a public page at
https://www.coursera.org/verify/<code> (or /verify/specialization/<code>).
A missing code returns 404. For an existing code we read the page (title,
Open Graph tags and text) and, when present, the certificate image it links,
to find the learner's name.

NOTE: Coursera's page markup is not a documented API and may change; when the
name cannot be read automatically the result falls back to "Needs review" with
the official link, never to "Fake".
"""

from __future__ import annotations

import html
import re

import cv2
import numpy as np

from ..extract import ocr, scale_to_width
from ..models import Record
from ..net import Fetcher, FetchError, host_allowed
from . import FOUND, NOT_FOUND, UNAVAILABLE, Lookup

_KEYS = r"(og:title|og:description|og:image|twitter:title|description)"
_VAL = r"""(?:"([^"]*)"|'([^']*)')"""  # a double- or single-quoted attribute value
_META_RE = re.compile(r"<meta[^>]+(?:property|name)=[\"']" + _KEYS + r"[\"'][^>]*content=" + _VAL, re.IGNORECASE)
_META_RE_REV = re.compile(r"<meta[^>]+content=" + _VAL + r"[^>]*(?:property|name)=[\"']" + _KEYS + r"[\"']",
                          re.IGNORECASE)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def parse_text(text: str) -> Record:
    """Pull name / course / date out of Coursera certificate text."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    rec = Record()
    for i, ln in enumerate(lines):
        if re.search(r"has\s+successfully\s+completed", ln, re.IGNORECASE):
            before = ln[: re.search(r"has\s+successfully", ln, re.IGNORECASE).start()].strip()
            rec.name = before or (lines[i - 1] if i > 0 else "")
            course = []
            for nxt in lines[i + 1:i + 4]:
                if re.search(r"online non-credit|authorized by|offered through", nxt, re.IGNORECASE):
                    break
                course.append(nxt)
            rec.course = " ".join(course)
            break
    m = re.search(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},\s+\d{4}", text or "")
    if m:
        rec.date = m.group(0)
    return rec


def _strip_html(markup: str) -> str:
    markup = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", markup, flags=re.IGNORECASE | re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", "\n", markup))


def _name_from_meta(texts: list[str]) -> str:
    patterns = [
        r"^(.+?)'s\s+(?:Coursera\s+)?(?:Course\s+)?(?:Certificate|Specialization|Professional)",
        r"[Cc]ompleted by\s+(.+?)(?:\s+on\b|[.,|]|$)",
        r"^(.+?)\s+(?:has\s+)?(?:successfully\s+)?completed\b",
    ]
    for text in texts:
        for pat in patterns:
            m = re.search(pat, text.strip())
            if m and 2 <= len(m.group(1)) <= 80:
                return m.group(1).strip()
    return ""


def lookup(fetcher: Fetcher, cid: str, url: str = "") -> Lookup:
    page_url = url if url and "coursera.org" in url else f"https://www.coursera.org/verify/{cid}"
    try:
        resp = fetcher.get(page_url)
    except FetchError:
        return Lookup(UNAVAILABLE, url=page_url, detail="Coursera could not be reached right now.")
    if resp.status in (404, 410):
        return Lookup(NOT_FOUND, url=page_url, detail="Coursera has no certificate with this code.")
    if resp.status != 200:
        return Lookup(UNAVAILABLE, url=page_url, detail=f"Coursera answered with HTTP {resp.status}.")

    markup = resp.text
    meta: dict[str, str] = {}
    for key, dq, sq in _META_RE.findall(markup):
        meta.setdefault(key.lower(), html.unescape(dq or sq))
    for dq, sq, key in _META_RE_REV.findall(markup):
        meta.setdefault(key.lower(), html.unescape(dq or sq))
    title = _TITLE_RE.search(markup)
    texts = [meta.get("og:title", ""), meta.get("twitter:title", ""),
             html.unescape(title.group(1)) if title else "", meta.get("og:description", "")]

    record = Record(name=_name_from_meta([t for t in texts if t]))
    image = None
    img_url = meta.get("og:image", "")
    if img_url and host_allowed(img_url):
        try:
            img_resp = fetcher.get(img_url)
            if img_resp.status == 200:
                image = cv2.imdecode(np.frombuffer(img_resp.body, np.uint8), cv2.IMREAD_COLOR)
        except FetchError:
            image = None
    if image is not None:
        from_image = parse_text(ocr(scale_to_width(image, 2000), psm=4))
        record.name = record.name or from_image.name
        record.course = from_image.course
        record.date = from_image.date

    page_text = "\n".join([*texts, _strip_html(markup)])
    return Lookup(FOUND, record, url=page_url, image=image, page_text=page_text)
