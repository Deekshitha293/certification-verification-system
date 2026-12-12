"""NPTEL / SWAYAM (India) e-certificates.

What an NPTEL e-certificate offers for checking, and what this module does:

* A printed roll number such as ``NPTEL23CS01S1234567`` (pattern: NPTEL + year +
  course code + S + digits) and usually the course code (``noc23-cs01``).
  These are checked for internal consistency only: there is no public,
  documented NPTEL lookup by roll number that we could call.
* A QR code / link to the certificate on NPTEL's own servers (``*.nptel.ac.in``).
  When a certificate carries such a link we download that one file from the
  official host (allowlisted, rate limited, cached, short timeout) and compare
  the name, course and roll number with the uploaded certificate.

Safety rules (teachers must never be misled):

* "Not found" or any error from NPTEL is never treated as proof of forgery:
  the exact URL layout of NPTEL's certificate store is not documented and may
  change, so those cases become "Needs review" with instructions.
* Only content actually served by an official NPTEL host counts as evidence;
  look-alike sites (e.g. ``nptel-certificate-verify.in``) are caught by the
  link checks before this module is used.
* No login, captcha or anti-bot protection is bypassed; only plain public
  HTTPS GET requests are made, at most one per second.

Status: built and tested with synthetic data only. It has NOT been tested
against live NPTEL servers (they were not reachable from the development
environment). Plug in a real certificate later; see tests/fixtures/README.md.
"""

from __future__ import annotations

import hashlib
import html
import re
import threading
import time
from collections import OrderedDict

from ..models import Record
from ..net import Fetcher, FetchError
from . import FOUND, NOT_FOUND, UNAVAILABLE, Lookup

VALIDATED_LIVE = False

ROLL_RE = re.compile(r"\bNPTEL\s?(\d{2})\s?([A-Z]{2,4})\s?(\d{1,4})\s?S\s?(\d{5,14})\b", re.IGNORECASE)
COURSE_CODE_RE = re.compile(r"\bnoc\s?(\d{2})\s?[-_]\s?([a-z]{2,4})\s?(\d{1,4})\b", re.IGNORECASE)
SCORE_RE = re.compile(r"consolidated\s+score\s+of\s+(\d{1,3})\s*%", re.IGNORECASE)
PERIOD_RE = re.compile(r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s?-\s?"
                       r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})", re.IGNORECASE)
GENERIC_PATHS = ("/noc", "/noc/", "/", "")

MIN_INTERVAL = 1.0  # seconds between requests to NPTEL (be polite)
CACHE_TTL = 6 * 3600
CACHE_SIZE = 300

_rate_lock = threading.Lock()
_last_request = 0.0
_cache: OrderedDict[str, tuple[float, Lookup]] = OrderedDict()
_cache_lock = threading.Lock()


def normalize_roll(raw: str) -> str:
    m = ROLL_RE.search(raw or "")
    if not m:
        return ""
    return f"NPTEL{m.group(1)}{m.group(2).upper()}{m.group(3)}S{m.group(4)}"


def find_rolls(text: str) -> list[str]:
    seen: list[str] = []
    for m in ROLL_RE.finditer(text or ""):
        roll = f"NPTEL{m.group(1)}{m.group(2).upper()}{m.group(3)}S{m.group(4)}"
        if roll not in seen:
            seen.append(roll)
    return seen


def course_code(text: str) -> str:
    m = COURSE_CODE_RE.search(text or "")
    return f"noc{m.group(1)}-{m.group(2).lower()}{m.group(3)}" if m else ""


def roll_matches_course(roll: str, code: str) -> bool | None:
    """Does the roll number belong to this course run? None if unknown."""
    r = ROLL_RE.search(roll or "")
    c = COURSE_CODE_RE.search(code or "")
    if not r or not c:
        return None
    return r.group(1) == c.group(1) and r.group(2).lower() == c.group(2).lower() and \
        int(r.group(3)) == int(c.group(3))


def looks_like_nptel(text: str) -> bool:
    low = (text or "").lower()
    return "nptel" in low or "swayam" in low or bool(ROLL_RE.search(text or ""))


def is_certificate_link(url: str) -> bool:
    """A link to one specific certificate (not NPTEL's home or the generic /noc page)."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    path = parts.path.rstrip("/").lower()
    if path in GENERIC_PATHS and not parts.query:
        return False
    return bool(ROLL_RE.search(url) or path.endswith(".pdf") or "certificate" in path or "q=" in parts.query)


def parse_text(text: str) -> Record:
    """Name / course / period from NPTEL certificate text (best effort)."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    rec = Record()
    for i, ln in enumerate(lines):
        low = ln.lower()
        if not rec.name and "awarded to" in low:
            after = ln[low.index("awarded to") + len("awarded to"):].strip(" :")
            rec.name = after or (lines[i + 1] if i + 1 < len(lines) else "")
        if not rec.course and ("completing the course" in low or "completed the course" in low):
            key = "completing the course" if "completing the course" in low else "completed the course"
            after = ln[low.index(key) + len(key):].strip(" :")
            rec.course = after or (lines[i + 1] if i + 1 < len(lines) else "")
    rec.name = re.sub(r"\s+", " ", rec.name).strip()
    rec.course = re.sub(r"\s+", " ", rec.course).strip()
    m = PERIOD_RE.search(text or "")
    if m:
        rec.date = re.sub(r"\s+", " ", m.group(1))
    return rec


def score(text: str) -> str:
    m = SCORE_RE.search(text or "")
    return m.group(1) if m else ""


def _wait_turn() -> None:
    global _last_request
    with _rate_lock:
        delay = MIN_INTERVAL - (time.monotonic() - _last_request)
        if delay > 0:
            time.sleep(delay)
        _last_request = time.monotonic()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def lookup(fetcher: Fetcher, url: str) -> Lookup:
    """Fetch the certificate the QR code / link points to, from NPTEL's own server."""
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(url)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    result = _lookup(fetcher, url)
    if result.status != UNAVAILABLE:  # do not remember temporary failures
        with _cache_lock:
            _cache[url] = (now, result)
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return result


def _lookup(fetcher: Fetcher, url: str) -> Lookup:
    _wait_turn()
    try:
        resp = fetcher.get(url)
    except FetchError:
        return Lookup(UNAVAILABLE, url=url, detail="NPTEL could not be reached right now.")
    if resp.status in (404, 410):
        return Lookup(NOT_FOUND, url=url, detail="NPTEL answered 'not found' for this certificate link.")
    if resp.status != 200 or not resp.body:
        return Lookup(UNAVAILABLE, url=url, detail=f"NPTEL answered with HTTP {resp.status}.")

    from ..extract import ExtractError, extract

    body = resp.body
    kind = resp.content_type.split(";")[0].strip().lower()
    if body[:5] == b"%PDF-" or kind == "application/pdf" or kind.startswith("image/"):
        name = "official.pdf" if body[:5] == b"%PDF-" else "official.png"
        try:
            ex = extract(name, body)
        except ExtractError:
            return Lookup(UNAVAILABLE, url=url, detail="The file NPTEL returned could not be read.")
        text = ex.text
        if not looks_like_nptel(text) and not parse_text(text).name:
            return Lookup(UNAVAILABLE, url=url, page_text=text,
                          detail="NPTEL returned a file that does not look like a certificate.")
        return Lookup(FOUND, parse_text(text), url=url, page_text=text,
                      image=ex.images[0] if ex.images else None,
                      file_sha256=hashlib.sha256(body).hexdigest(), kind="document")

    # An HTML page: use it only if it clearly shows one certificate.
    text = _strip_html(resp.text)
    if not find_rolls(text):
        return Lookup(UNAVAILABLE, url=url, page_text=text,
                      detail="NPTEL's page did not show a certificate that could be read automatically.")
    return Lookup(FOUND, parse_text(text), url=url, page_text=text, kind="page")


def _strip_html(markup: str) -> str:
    markup = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", markup, flags=re.IGNORECASE | re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", "\n", markup))


MANUAL_HELP = ("Scan the QR code on the certificate with a phone (it should open a page on nptel.ac.in), "
               "or check the roll number and score at https://nptel.ac.in/noc.")
