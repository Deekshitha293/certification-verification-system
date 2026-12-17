"""The verification pipeline: Submission -> Result.

Principle: a certificate is only called FAKE on hard evidence (fake website,
id unknown to the issuer, name/course different from the issuer's record,
certificate belonging to another person). Anything uncertain becomes
"Needs review" with the reason, so no student is wrongly accused.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np
from rapidfuzz import fuzz

from . import links as L
from .extract import PRINTED_OCR, Extracted, ExtractError, extract, hash_distance, image_hash
from .models import FAIL, FAKE, GENUINE, INFO, PASS, REVIEW, WARN, Record, Result, Submission
from .names import MATCH, MISMATCH, PARTIAL, best_line_similarity, compare_names, normalize
from .net import Fetcher, FetchError
from .platforms import FOUND, NOT_FOUND, Lookup, coursera, nptel, udemy

log = logging.getLogger(__name__)

EDITING_TOOLS = (
    "canva", "photoshop", "illustrator", "gimp", "inkscape", "ilovepdf", "smallpdf", "sejda",
    "pdfescape", "pdf-xchange", "phantompdf", "nitro", "wondershare", "pdfelement", "libreoffice",
    "openoffice", "microsoft® word", "microsoft word", "wps", "google docs", "paint.net", "picsart",
    "pixlr", "snapseed", "fotor", "photopea", "coreldraw", "affinity", "pdf24", "foxit editor",
)
# Warnings that stop mattering once the issuer has confirmed the content.
_SOFT_WARNINGS = {"EDITED_WITH", "TEXT_LAYER", "VISUAL_DIFF", "ID_MISMATCH", "UNKNOWN_LINK"}
# Platforms whose official answer is a web page we parse heuristically: until the
# parser is validated with real certificates, its findings never decide alone.
_PAGE_PARSED = {"coursera"}
# Conclusions drawn from a parsed page that are downgraded for unvalidated platforms.
_PARSED_FAILS = {"OWNER_MISMATCH", "NAME_EDITED", "COURSE_EDITED"}
UNVALIDATED_MESSAGE = {
    "coursera": "Coursera verification currently requires manual review when the official page cannot be "
                "checked automatically. Automatic reading of Coursera's page has not yet been validated with "
                "real certificates, so open the verification link and confirm the name and course.",
}
# How close two page hashes must be before the pages are compared pixel by pixel.
IMAGE_HASH_CANDIDATE = 12

@dataclass
class Context:
    fetcher: Fetcher
    cache: dict[tuple[str, str], Lookup] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def cached(self, key: tuple[str, str], fn: Callable[[], Lookup]) -> Lookup:
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        value = fn()
        with self.lock:
            self.cache[key] = value
        return value


@dataclass
class _Candidate:
    platform: str
    cid: str
    url: str
    where: str

    @property
    def exact(self) -> bool:
        return self.where != PRINTED_OCR


def split_links(text: str) -> list[str]:
    urls = L.extract_urls(text)
    for m in re.finditer(L.UDEMY_ID, text or "", re.IGNORECASE):
        bare = f"https://ude.my/{m.group(1)}"
        if not any(m.group(1).lower() in u.lower() for u in urls):
            urls.append(bare)
    if not urls and text and text.strip() and " " not in text.strip():
        urls.append(L.normalize_url(text))
    return urls


def _platform_from_text(text: str) -> str:
    low = (text or "").lower()
    if "udemy" in low or "ude.my" in low or re.search(r"\buc-[0-9a-f]{8}", low):
        return "udemy"
    if "coursera" in low:
        return "coursera"
    if nptel.looks_like_nptel(text or ""):
        return "nptel"
    return ""


# Wording found on every course certificate we know of ("Certificate of
# Completion", "This is to certify", "NPTEL Online Certification", badges...).
_CERT_WORDS = ("certificate", "certify", "certifies", "certified", "certification", "completion",
               "completed", "awarded", "accomplishment", "credential", "diploma", "achievement",
               "successfully", "badge", "honour", "honor", "elite")
NOT_CERTIFICATE = "NOT_CERTIFICATE"


def looks_like_certificate(text: str) -> bool:
    """True when the text carries certificate wording or an issuer's name.
    Tolerates OCR noise ("certiflcate", "c0mpletion") with a fuzzy match."""
    if _platform_from_text(text):
        return True
    low = (text or "").lower().replace("0", "o").replace("1", "i")
    if any(L.PLATFORMS[k].name.lower() in low for k in L.PLATFORMS):
        return True
    for token in set(re.findall(r"[a-z]{5,}", low)):
        for word in _CERT_WORDS:
            if token == word or token.startswith(word) or (
                    len(word) >= 7 and len(token) >= 7 and fuzz.ratio(token, word) >= 85):
                return True
    return False


def _readable_chars(text: str) -> int:
    return len(re.sub(r"[^A-Za-z0-9]", "", text or ""))


def _platform_name(key: str) -> str:
    return L.PLATFORMS[key].name if key in L.PLATFORMS else key


# ---------------------------------------------------------------- visual check

def _region_name(y_frac: float, platform: str) -> str:
    if platform == "udemy":
        if y_frac < 0.2:
            return "certificate number"
        if y_frac < 0.55:
            return "course title"
        if y_frac < 0.88:
            return "student name"
        return "date / course length"
    return "top" if y_frac < 0.33 else "middle" if y_frac < 0.66 else "bottom"


def visual_compare(official: np.ndarray, uploaded: np.ndarray, platform: str) -> tuple[str, list[str]]:
    """Compare the uploaded certificate with the issuer's own image.
    Returns ("identical" | "different" | "not_comparable", [changed areas])."""
    oh, ow = official.shape[:2]
    uh, uw = uploaded.shape[:2]
    if abs(ow / oh - uw / uh) > 0.03:
        return "not_comparable", []
    size = (1200, int(1200 * oh / ow))
    a = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(official, size, interpolation=cv2.INTER_AREA),
                                      cv2.COLOR_BGR2GRAY), (5, 5), 0)
    b = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(uploaded, size, interpolation=cv2.INTER_AREA),
                                      cv2.COLOR_BGR2GRAY), (5, 5), 0)
    diff = cv2.absdiff(a, b)
    _, mask = cv2.threshold(diff, 60, 255, cv2.THRESH_BINARY)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    ratio = float(np.count_nonzero(mask)) / mask.size
    if ratio < 0.002:
        return "identical", []
    if ratio > 0.25:  # shifted / re-rendered: pixel comparison is meaningless
        return "not_comparable", []
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    areas: list[str] = []
    for c in sorted(contours, key=cv2.contourArea, reverse=True):
        if cv2.contourArea(c) < 150:
            continue
        x, y, w, h = cv2.boundingRect(c)
        area = _region_name((y + h / 2) / size[1], platform)
        if area not in areas:
            areas.append(area)
    return ("different", areas) if areas else ("identical", [])


# ---------------------------------------------------------------- main entry

def verify(sub: Submission, ctx: Context, index: int = 0, artifacts: dict | None = None) -> Result:
    """Check one submission. If `artifacts` is given it receives extra outputs
    (currently "official_image": the issuer's copy, for side-by-side review)."""
    r = Result(index=index, source=sub.source, student_name=sub.student_name.strip(),
               student_email=sub.student_email, roll_number=sub.roll_number,
               file_name=sub.file_name, input_link=sub.link.strip())
    started = time.monotonic()
    try:
        _verify(sub, ctx, r, artifacts if artifacts is not None else {})
    except Exception:  # never let one bad certificate break a whole batch
        log.exception("verification crashed for item %d", index)
        r.add(WARN, "INTERNAL", "Something went wrong while checking this certificate. Please check it manually.")
    decide(r)
    log.info("item %d checked in %.1fs: %s (%s)", index, time.monotonic() - started, r.status, r.platform or "-")
    return r


def _verify(sub: Submission, ctx: Context, r: Result, artifacts: dict) -> None:
    ex: Extracted | None = None
    file_bytes, file_name = sub.file_bytes, sub.file_name

    found_links: list[tuple[str, str]] = [(u, "submitted link") for u in split_links(sub.link)]

    # A submitted Google Drive / OneDrive link is the certificate file itself.
    if not file_bytes:
        for url, _ in list(found_links):
            info = L.classify(url)
            if info.kind == L.CLOUD_FILE:
                found_links.remove((url, "submitted link"))
                file_bytes, file_name = _download_cloud_file(ctx, info, r)

    if file_bytes:
        try:
            ex = extract(file_name, file_bytes)
        except ExtractError as exc:
            r.add(WARN, "UNREADABLE", str(exc))
        if ex:
            for note in ex.notes:
                r.add(INFO, "NOTE", note)
            found_links.extend(ex.urls)
            _check_metadata(ex, r)
            r.technical["file_sha256"] = ex.sha256
            if ex.images:
                r.technical["image_hash"] = image_hash(ex.images[0])
            qr = [u for u, where in ex.urls if where == "QR code"]
            if qr:
                r.technical["qr_targets"] = qr
            r.technical["text_source"] = "PDF text layer" if len(ex.text_layer) >= 40 else (
                "OCR" if ex.ocr_text else "none")

    text = ex.text if ex else ""
    text_platform = _platform_from_text(text)

    candidates = _classify_links(found_links, ctx, r, text_platform)

    # Udemy ids printed as plain text ("Certificate no: UC-...") in a PDF text layer.
    if ex and ex.text_layer and text_platform == "udemy":
        for m in re.finditer(L.UDEMY_ID, ex.text_layer, re.IGNORECASE):
            cid = "UC-" + m.group(1)[3:]
            if not any(c.cid == cid for c in candidates):
                candidates.append(_Candidate("udemy", cid, udemy.PAGE_URL.format(cid), "printed on the certificate"))

    # Udemy ids read by OCR from the picture (no link on the certificate).
    if ex and ex.ocr_text and (text_platform == "udemy" or any(c.platform == "udemy" for c in candidates)):
        _add_udemy_ocr_candidates(ex, ctx, r, candidates)

    if ex and _not_a_certificate(ex, candidates, r) and not candidates:
        return  # nothing on it to verify; the teacher must ask for the real certificate

    platform = next((c.platform for c in candidates if c.cid), "") or next(
        (c.platform for c in candidates), "") or text_platform
    r.platform = _platform_name(platform) if platform else ""
    r.platform_key = platform
    if ex and platform == "udemy" and ex.kind == "pdf" and len(ex.text_layer) > 40:
        r.add(WARN, "TEXT_LAYER", "Genuine Udemy PDFs contain only a picture, but this PDF has typed, "
                                  "editable text: typical of a certificate re-created in an editor.")

    if platform == "nptel":
        _verify_nptel(ex, sub, ctx, r, [c for c in candidates if c.platform == "nptel"], artifacts)
        return

    ids = [c for c in candidates if c.cid and c.platform == platform]
    if not platform:
        if not found_links and not file_bytes:
            r.add(WARN, "NOTHING_SUBMITTED", "No certificate was submitted for this student: no file and no "
                                             "verification link. Ask the student to submit the certificate.")
        elif not found_links:
            r.add(WARN, "NO_LINK", "No verification link or certificate id was found. Ask the student for "
                                   "the official verification link.")
        return
    if not ids:
        if platform in ("udemy", "coursera"):
            r.add(WARN, "NO_ID", f"Could not find the {_platform_name(platform)} certificate id. "
                                 "Ask the student for the official verification link.")
        else:
            _non_auto_platform(platform, candidates, r)
        return

    exact_ids = {c.cid for c in ids if c.exact}
    if len(exact_ids) > 1:
        r.add(WARN, "ID_CONFLICT", "The submission contains different certificate ids "
                                   f"({', '.join(sorted(exact_ids))}): the link may not belong to this certificate.")
    chosen = next((c for c in ids if c.exact), ids[0])
    r.certificate_id = chosen.cid
    if platform not in ("udemy", "coursera"):
        _non_auto_platform(platform, candidates, r)
        return

    lookup = _lookup(ctx, platform, chosen)
    r.verification_url = lookup.url or chosen.url
    _record_lookup(r, lookup)
    validated = L.PLATFORMS[platform].validated
    if lookup.status == NOT_FOUND and not validated:
        r.add(WARN, "NOT_FOUND_UNVALIDATED", f"{_platform_name(platform)} answered 'not found' for {chosen.cid}. "
                                             "This is not treated as proof because the automatic "
                                             f"{_platform_name(platform)} check has not been validated yet: "
                                             "open the link to check.")
        return
    if lookup.status == NOT_FOUND:
        if chosen.exact:
            r.add(FAIL, "NOT_FOUND", f"{_platform_name(platform)} has no certificate with id {chosen.cid}. "
                                     "The certificate or link is fake.")
        else:
            r.add(WARN, "NOT_FOUND_OCR", f"The id read from the image ({chosen.cid}) was not found on "
                                         f"{_platform_name(platform)}. It may be misread: open the link to check.")
        return
    if lookup.status != FOUND:
        r.add(WARN, "UNAVAILABLE", f"{lookup.detail} Open the verification link to check manually.")
        if platform in UNVALIDATED_MESSAGE:
            r.add(WARN, "UNVALIDATED", UNVALIDATED_MESSAGE[platform])
        return

    if lookup.image is not None:
        artifacts["official_image"] = lookup.image
    _compare_with_official(platform, lookup, ex, sub, ctx, r, chosen)
    if platform in _PAGE_PARSED and not validated:
        _apply_unvalidated_policy(platform, r)


def _not_a_certificate(ex: Extracted, candidates: list, r: Result) -> bool:
    """Flag uploads that are not certificates (photos, screenshots, blank or
    unrelated documents). Never decides "Fake": the teacher asks for the real one."""
    from_file = [c for c in candidates if c.where != "submitted link"]
    if from_file or looks_like_certificate(ex.text):
        return False
    if not ex.text_layer and not ex.ocr_text and any("OCR is not installed" in n for n in ex.notes):
        return False  # cannot read images on this computer: do not guess
    if _readable_chars(ex.text) < 25:
        message = ("This file does not look like a certificate: no readable text was found on it (it may be a "
                   "photo, a blank page or a very blurred scan). Ask the student to upload the certificate "
                   "itself: the PDF downloaded from the course website, or its official verification link.")
    else:
        message = ("This file does not look like a certificate: it has no certificate wording (such as "
                   "'Certificate of Completion') and no course platform's name or verification link. Ask "
                   "the student to upload the certificate itself: the PDF downloaded from the course website, "
                   "or its official verification link.")
    r.add(WARN, NOT_CERTIFICATE, message)
    r.technical["not_certificate"] = True
    return True


def _record_lookup(r: Result, lookup: Lookup) -> None:
    r.technical["issuer_response"] = {"status": lookup.status, "detail": lookup.detail, "url": lookup.url,
                                      "kind": lookup.kind}


def _apply_unvalidated_policy(platform: str, r: Result) -> None:
    for f in r.findings:
        if f.level == FAIL and f.code in _PARSED_FAILS:
            f.level = WARN
            f.message += " (Read automatically from the official page; please confirm by opening the link.)"
    r.add(WARN, "UNVALIDATED", UNVALIDATED_MESSAGE.get(platform, "Automatic checking for this platform has not "
                                                                 "been validated yet: confirm manually."))


# ---------------------------------------------------------------- NPTEL / SWAYAM

def _verify_nptel(ex: Extracted | None, sub: Submission, ctx: Context, r: Result,
                  links: list[_Candidate], artifacts: dict) -> None:
    text = ex.text if ex else ""
    exact_text = bool(ex and len(ex.text_layer) >= 40)
    printed = nptel.find_rolls(text)
    on_cert = nptel.parse_text(text)
    if ex:
        r.on_certificate = on_cert
    roll = printed[0] if printed else ""
    submitted_roll = nptel.normalize_roll(sub.roll_number)
    code = nptel.course_code(text)
    r.certificate_id = roll or next((c.cid for c in links if c.cid), "") or submitted_roll
    if code:
        r.technical["nptel_course_code"] = code
    if nptel.score(text):
        r.technical["nptel_score"] = nptel.score(text) + "%"

    if len(printed) > 1:
        r.add(WARN, "ID_CONFLICT", f"The certificate shows more than one NPTEL roll number ({', '.join(printed)}).")
    if roll and code and nptel.roll_matches_course(roll, code) is False:
        r.add(WARN, "NPTEL_CODE_MISMATCH", f"The roll number {roll} does not belong to the course code {code} "
                                           "printed on the certificate. Check it manually.")
    if roll and submitted_roll and submitted_roll != roll:
        r.add(WARN, "ROLL_MISMATCH", f"The student entered roll number {submitted_roll}, but the certificate "
                                     f"shows {roll}.")

    specific = [c for c in links if nptel.is_certificate_link(c.url)]
    for c in links:
        if c not in specific:
            r.add(INFO, "NPTEL_GENERAL_LINK", f"General NPTEL link ({c.url}); it does not point to one certificate.")
    if not specific:
        r.verification_url = "https://nptel.ac.in/noc"
        r.add(WARN, "NPTEL_MANUAL", "No link to this specific certificate on NPTEL's website was found "
                                    f"(roll number: {roll or 'not found'}). {nptel.MANUAL_HELP}")
        return

    chosen = next((c for c in specific if c.where == "QR code"), specific[0])
    other_ids = {c.cid for c in specific if c.cid}
    if roll and other_ids and roll not in other_ids:
        r.add(WARN, "ID_CONFLICT", f"The certificate's link/QR code refers to {', '.join(sorted(other_ids))}, "
                                   f"but the certificate shows roll number {roll}.")
    r.verification_url = chosen.url
    if not ctx.fetcher.enabled:
        r.add(WARN, "UNAVAILABLE", f"Online checks are switched off. {nptel.MANUAL_HELP}")
        return
    lookup = ctx.cached(("nptel", chosen.url), lambda: nptel.lookup(ctx.fetcher, chosen.url))
    _record_lookup(r, lookup)
    if lookup.status == NOT_FOUND:
        r.add(WARN, "NOT_FOUND_UNVALIDATED", "NPTEL answered 'not found' for this certificate's link. The link may "
                                             "have been altered, but NPTEL also moves old files, so this is not "
                                             f"proof of forgery. Ask the student for the original e-certificate. "
                                             f"{nptel.MANUAL_HELP}")
        return
    if lookup.status != FOUND:
        r.add(WARN, "UNAVAILABLE", f"{lookup.detail} {nptel.MANUAL_HELP}")
        return

    official = lookup.record
    official_rolls = nptel.find_rolls(lookup.page_text)
    if official_rolls:
        r.technical["official_id"] = official_rolls[0]
    if lookup.image is not None:
        artifacts["official_image"] = lookup.image
    r.official = official
    issued = f" (issued to {official.name}" + (f" for '{official.course}'" if official.course else "") + ")" \
        if official.name else ""
    r.add(PASS, "OFFICIAL_FOUND", f"NPTEL's website returned this certificate{issued}.")
    r.add(INFO, "NPTEL_METHOD", "Checked against the certificate file served by nptel.ac.in for the certificate's "
                                "own QR code / link.")
    if not official.name:
        r.add(WARN, "OFFICIAL_NAME_UNREAD", "The name on NPTEL's copy could not be read automatically. "
                                            "Open the verification link to confirm it.")

    if roll and official_rolls:
        if roll in official_rolls:
            r.add(PASS, "ROLL_MATCH", f"The roll number {roll} matches NPTEL's copy.")
        elif exact_text:
            r.add(FAIL, "ROLL_EDITED", f"The certificate shows roll number {roll}, but NPTEL's copy for its link "
                                       f"shows {official_rolls[0]}. The link belongs to a different certificate.")
        else:
            r.add(WARN, "ROLL_UNCLEAR", f"The roll number read from the image ({roll}) differs from NPTEL's "
                                        f"copy ({official_rolls[0]}); it may be misread.")

    if ex is not None and lookup.file_sha256 and lookup.file_sha256 == ex.sha256:
        r.add(PASS, "SAME_FILE", "The uploaded file is exactly NPTEL's original file.")
    if ex is not None:
        _compare_file_content("nptel", official, on_cert, ex, lookup, ctx, r, chosen)
    _check_owner("nptel", official, sub, r)


def _download_cloud_file(ctx: Context, info: L.LinkInfo, r: Result) -> tuple[bytes | None, str]:
    if info.cloud_service == "Google Drive":
        file_id = L.google_drive_file_id(info.url)
        if file_id:
            try:
                resp = ctx.fetcher.get(f"https://drive.google.com/uc?export=download&id={file_id}")
                if resp.status == 200 and not resp.content_type.startswith("text/html"):
                    r.add(INFO, "DRIVE", "Certificate file downloaded from Google Drive.")
                    r.file_name = r.file_name or f"Google Drive file {file_id}"
                    return resp.body, f"drive-{file_id}"
            except FetchError:
                pass
    r.add(WARN, "CLOUD_FILE", f"The certificate is a {info.cloud_service} file that is not publicly "
                              "downloadable. Download the form's upload folder as a ZIP and use "
                              "'Certificate files' instead.")
    return None, ""


def _check_metadata(ex: Extracted, r: Result) -> None:
    for key in ("Producer", "Creator", "Software"):
        value = ex.metadata.get(key, "")
        low = value.lower()
        tool = next((t for t in EDITING_TOOLS if t in low), None)
        if tool:
            r.add(WARN, "EDITED_WITH", f"The file was saved with an editing tool ({value}).")
            return


def _classify_links(found: list[tuple[str, str]], ctx: Context, r: Result,
                    text_platform: str) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    for url, where in found:
        info = L.classify(url)
        if info.kind == L.SHORTENER:
            try:
                chain = ctx.fetcher.resolve_redirects(info.url)
            except FetchError:
                chain = [info.url]
            if len(chain) > 1:
                final = L.classify(chain[-1])
                r.add(INFO, "SHORT_LINK", f"Short link {info.host} leads to {final.host}.")
                info = final
            else:
                r.add(WARN, "SHORT_LINK", f"Short link ({info.url}) could not be followed; "
                                          "ask for the full verification link.")
                continue
        if info.kind == L.LOOKALIKE:
            r.add(FAIL, "FAKE_SITE", f"Fake verification link ({where}): {info.reason}")
        elif info.kind == L.UNKNOWN:
            # A genuine PDF may link to other sites; only the link offered as *proof* counts.
            if text_platform and where in ("submitted link", "QR code"):
                name = _platform_name(text_platform)
                r.add(FAIL, "FAKE_SITE", f"The certificate claims to be from {name}, but its verification "
                                         f"link ({where}) goes to '{info.host}', which is not {name}.")
            else:
                r.add(WARN, "UNKNOWN_LINK", f"{info.reason} ({info.host}, {where})")
        elif info.kind == L.OFFICIAL:
            candidates.append(_Candidate(info.platform, info.certificate_id, info.url, where))
        elif info.kind == L.CLOUD_FILE and where != "submitted link":
            r.add(INFO, "CLOUD_LINK", f"Link to a {info.cloud_service} file ({where}).")
        elif info.kind == L.INVALID and where == "submitted link":
            r.add(WARN, "BAD_LINK", f"'{url}' is not a valid link.")
    return candidates


def _add_udemy_ocr_candidates(ex: Extracted, ctx: Context, r: Result, candidates: list[_Candidate]) -> None:
    if any(c.platform == "udemy" and c.cid and c.exact for c in candidates):
        return
    header = udemy.read_header_ids(ex.images[0]) if ex.images else ""
    ranked = udemy.candidate_ids(ex.ocr_text, header)
    if not ranked:
        return
    tried: list[str] = []
    for cid, _votes in ranked[:3]:
        for option in [cid, *udemy.ambiguous_variants(cid)]:
            if option in tried:
                continue
            tried.append(option)
            if ctx.fetcher.enabled and udemy.exists(ctx.fetcher, option):
                r.add(INFO, "ID_OCR", f"Certificate id read from the image: {option}.")
                candidates.append(_Candidate("udemy", option, udemy.PAGE_URL.format(option), "image"))
                return
    top, votes = ranked[0]
    # Several independent readings agree on an id the issuer does not know: treat as exact.
    where = "image (consistent reading)" if votes >= 3 else PRINTED_OCR
    candidates.append(_Candidate("udemy", top, udemy.PAGE_URL.format(top), where))


def _lookup(ctx: Context, platform: str, c: _Candidate) -> Lookup:
    if platform == "udemy":
        return ctx.cached(("udemy", c.cid), lambda: udemy.lookup(ctx.fetcher, c.cid))
    return ctx.cached(("coursera", c.cid), lambda: coursera.lookup(ctx.fetcher, c.cid, c.url))


def _non_auto_platform(platform: str, candidates: list[_Candidate], r: Result) -> None:
    url = next((c.url for c in candidates if c.platform == platform), "")
    r.verification_url = url
    r.add(WARN, "MANUAL_PLATFORM", f"The link is on the official {_platform_name(platform)} website. "
                                   "Automatic checking for this platform is not available yet: open the link "
                                   "and confirm the name and course.")


def _compare_with_official(platform: str, lookup: Lookup, ex: Extracted | None, sub: Submission,
                           ctx: Context, r: Result, chosen: _Candidate) -> None:
    official = lookup.record
    name = _platform_name(platform)

    if not official.name and lookup.page_text:
        for candidate in filter(None, [sub.student_name]):
            if best_line_similarity(candidate, lookup.page_text) >= 88:
                official.name = candidate
    r.official = official
    issued = f" (issued to {official.name}" + (f" for '{official.course}'" if official.course else "") + \
             (f" on {official.date}" if official.date else "") + ")" if official.name else ""
    r.add(PASS, "OFFICIAL_FOUND", f"{name} confirms this certificate exists{issued}.")
    if not official.name:
        r.add(WARN, "OFFICIAL_NAME_UNREAD", f"The name on {name}'s official page could not be read "
                                            "automatically. Open the verification link to confirm it.")

    if ex is not None:
        parser = udemy.parse_text if platform == "udemy" else coursera.parse_text
        on_cert = parser(ex.ocr_text if platform == "udemy" and ex.ocr_text else ex.text)
        r.on_certificate = on_cert
        _compare_file_content(platform, official, on_cert, ex, lookup, ctx, r, chosen)

    _check_owner(platform, official, sub, r)

    if sub.claimed_course and official.course and \
            fuzz.token_set_ratio(normalize(sub.claimed_course), normalize(official.course)) < 50:
        r.add(WARN, "COURSE_CLAIM", f"The student said the course is '{sub.claimed_course}', but the "
                                    f"certificate is for '{official.course}'.")


def _check_owner(platform: str, official: Record, sub: Submission, r: Result) -> None:
    name = _platform_name(platform)
    if sub.student_name and official.name:
        verdict = compare_names(sub.student_name, official.name)
        source = "file name" if sub.name_from_filename else "submitted"
        if verdict == MATCH:
            r.add(PASS, "OWNER_MATCH", f"The certificate belongs to the student ({official.name}).")
        elif verdict == PARTIAL:
            r.add(WARN, "OWNER_PARTIAL", f"Student name '{sub.student_name}' only partly matches the name on "
                                         f"the certificate '{official.name}'.")
        elif verdict == MISMATCH:
            if sub.name_from_filename:
                r.add(WARN, "OWNER_MISMATCH_FILENAME", f"The file name suggests '{sub.student_name}', but the "
                                                       f"certificate was issued to '{official.name}'.")
            else:
                r.add(FAIL, "OWNER_MISMATCH", f"This certificate belongs to someone else: {source} name "
                                              f"'{sub.student_name}', but {name} issued it to '{official.name}'.")
    elif official.name and not sub.student_name:
        r.add(INFO, "NO_STUDENT_NAME", f"No student name was given, so ownership was not checked. "
                                       f"Issued to: {official.name}.")


def _compare_file_content(platform: str, official: Record, on_cert: Record, ex: Extracted,
                          lookup: Lookup, ctx: Context, r: Result, chosen: _Candidate) -> None:
    text = ex.text
    if official.name:
        sim = best_line_similarity(official.name, text)
        cert_vs_official = compare_names(on_cert.name, official.name) if on_cert.name else None
        r.technical["name_similarity"] = round(sim)
        if sim >= 85 or cert_vs_official == MATCH:
            r.add(PASS, "NAME_ON_CERT", "The name on the uploaded certificate matches the official record.")
        elif cert_vs_official == MISMATCH:
            r.add(FAIL, "NAME_EDITED", f"The name on the uploaded certificate is '{on_cert.name}', but the "
                                       f"official record says '{official.name}'. The name was changed.")
        else:
            r.add(WARN, "NAME_UNCLEAR", f"Could not clearly find the official name '{official.name}' on the "
                                        "uploaded certificate.")
    if official.course:
        sim = best_line_similarity(official.course, text)
        if sim >= 80:
            r.add(PASS, "COURSE_ON_CERT", "The course on the uploaded certificate matches the official record.")
        elif on_cert.course and fuzz.token_set_ratio(normalize(on_cert.course), normalize(official.course)) < 60:
            r.add(FAIL, "COURSE_EDITED", f"The course on the uploaded certificate is '{on_cert.course}', but "
                                         f"the official record says '{official.course}'.")
        else:
            r.add(WARN, "COURSE_UNCLEAR", "Could not clearly find the official course title on the upload.")

    if lookup.image is not None and ex.images:
        state, areas = visual_compare(lookup.image, ex.images[0], platform)
        r.technical["visual_comparison"] = state + (f" ({', '.join(areas)})" if areas else "")
        if state == "identical":
            r.add(PASS, "VISUAL_MATCH", "The uploaded certificate looks identical to the official copy.")
        elif state == "different":
            r.add(WARN, "VISUAL_DIFF", "The uploaded certificate differs from the official copy in: "
                                       + ", ".join(areas) + ".")

    if platform == "udemy" and ex.kind == "pdf" and ctx.fetcher.enabled:
        official_pdf = udemy.official_pdf(ctx.fetcher, chosen.cid)
        if official_pdf and _same_pdf(official_pdf, ex):
            r.add(PASS, "SAME_FILE", "The uploaded PDF is byte-for-byte Udemy's original file.")


def _same_pdf(official: bytes, ex: Extracted) -> bool:
    return hashlib.sha256(official).hexdigest() == ex.sha256


# ---------------------------------------------------------------- verdicts

def decide(r: Result) -> None:
    codes = {f.code for f in r.findings if f.level == PASS}
    had_file = bool(r.file_name)
    confirmed = "OFFICIAL_FOUND" in codes and (
        "NAME_ON_CERT" in codes or "SAME_FILE" in codes or not had_file)
    if confirmed:
        for f in r.findings:
            if f.level == WARN and f.code in _SOFT_WARNINGS:
                f.level = INFO

    fails = [f for f in r.findings if f.level == FAIL]
    warns = sorted((f for f in r.findings if f.level == WARN), key=lambda f: f.code != NOT_CERTIFICATE)
    if fails:
        r.status, r.summary = FAKE, fails[0].message
    elif confirmed and not warns:
        r.status = GENUINE
        who = r.official.name if r.official and r.official.name else "the student"
        course = f" for '{r.official.course}'" if r.official and r.official.course else ""
        r.summary = f"Confirmed by {r.platform}: issued to {who}{course}."
    else:
        r.status = REVIEW
        r.summary = warns[0].message if warns else "Could not be confirmed automatically."


DUP_SAME_STUDENT = "Duplicate submission"
DUP_SHARED = "Possible shared certificate"
DUP_UNCLEAR = "Needs review"


def _same_person(a: str, b: str) -> bool | None:
    if not a or not b:
        return None
    return compare_names(a, b) != MISMATCH


def _ids_conflict(a: dict, b: dict) -> bool:
    return bool(a.get("cert_id") and b.get("cert_id") and
                (a.get("platform"), a.get("cert_id")) != (b.get("platform"), b.get("cert_id")))


def finalize_batch(results: list[Result],
                   history: Callable[[str, str], list[dict]] | None = None,
                   earlier: list[dict] | None = None,
                   images_match: Callable[[tuple[str, int], tuple[str, int]], bool] | None = None,
                   job_id: str = "") -> None:
    """Batch-level checks: the same certificate submitted more than once.

    Matches on (1) the same certificate id, (2) a byte-identical file, or
    (3) a visually identical page (PDF vs JPG/PNG, renamed files) confirmed by a
    pixel comparison. Earlier batches are included via `history` (certificate
    ids) and `earlier` (file fingerprints). A duplicate alone never makes a
    certificate "Fake"; only a confirmed identity conflict (the issuer names a
    different student) does, and that is decided by the ownership check.
    """
    refs = {id(r): (job_id, r.index) for r in results}
    entries = [dict(ref=refs[id(r)], student_name=r.student_name, source=r.source, platform=r.platform,
                    cert_id=r.certificate_id, sha=r.technical.get("file_sha256", ""),
                    ihash=r.technical.get("image_hash", ""), at="", batch="this batch", current=True, result=r)
               for r in results]
    for prev in earlier or []:
        entries.append(dict(ref=(prev["job_id"], prev.get("idx")), student_name=prev.get("student_name") or "",
                            source=prev.get("source") or "", platform=prev.get("platform") or "",
                            cert_id=prev.get("cert_id") or "", sha=prev.get("file_sha256") or "",
                            ihash=prev.get("image_hash") or "", at=(prev.get("created_at") or "")[:10],
                            batch=prev.get("title") or "an earlier batch", current=False, result=None))
    if history:  # earlier batches that only recorded a certificate id
        seen_refs = {e["ref"] for e in entries}
        for r in results:
            if r.certificate_id:
                for prev in history(r.platform, r.certificate_id):
                    ref = (prev["job_id"], prev.get("idx"))
                    if ref in seen_refs:
                        continue
                    seen_refs.add(ref)
                    entries.append(dict(ref=ref, student_name=prev.get("student_name") or "",
                                        source=prev.get("source") or "", platform=r.platform,
                                        cert_id=r.certificate_id, sha="", ihash="",
                                        at=(prev.get("created_at") or "")[:10], batch="an earlier batch",
                                        current=False, result=None))

    def match_reasons(a: dict, b: dict) -> list[str]:
        reasons = []
        if a["cert_id"] and not _ids_conflict(a, b) and a["cert_id"] == b["cert_id"]:
            reasons.append("same certificate ID")
        if a["sha"] and a["sha"] == b["sha"]:
            reasons.append("identical file")
        elif (a["ihash"] and b["ihash"] and not _ids_conflict(a, b)
                and hash_distance(a["ihash"], b["ihash"]) <= IMAGE_HASH_CANDIDATE
                and images_match is not None and a["ref"][1] is not None and b["ref"][1] is not None
                and images_match(a["ref"], b["ref"])):
            reasons.append("visually identical certificate")
        return reasons

    for r in results:
        me = next(e for e in entries if e["result"] is r)
        matches: list[tuple[dict, str]] = []
        for other in entries:
            if other is me:
                continue
            found = match_reasons(me, other)
            if found:
                matches.append((other, ", ".join(found)))
        if not matches:
            continue
        same = [_same_person(me["student_name"], o["student_name"]) for o, _ in matches]
        if any(v is False for v in same):
            category = DUP_SHARED
        elif all(v is True for v in same):
            category = DUP_SAME_STUDENT
        else:
            category = DUP_UNCLEAR
        reasons = sorted({part for _, reason in matches for part in reason.split(", ")})
        submissions = [me, *[o for o, _ in matches]]
        submissions.sort(key=lambda e: (e["current"], e["at"], e["ref"][1] if e["ref"][1] is not None else 0))
        r.duplicates = [{
            "category": category,
            "reason": ", ".join(reasons),
            "submissions": [{"job_id": e["ref"][0], "idx": e["ref"][1], "student_name": e["student_name"],
                             "source": e["source"], "batch": e["batch"], "at": e["at"], "this": e is me,
                             "first": i == 0} for i, e in enumerate(submissions)],
        }]
        others = [o for o, _ in matches]
        described = ", ".join(f"{o['source']}" + (f" ({o['student_name']})" if o["student_name"] else "")
                              + ("" if o["current"] else f" in {o['batch']}" + (f" on {o['at']}" if o["at"] else ""))
                              for o in others[:5])
        earlier_only = all(not o["current"] for o in others)
        code = "SEEN_BEFORE" if earlier_only else "DUPLICATE"
        if category == DUP_SAME_STUDENT:
            r.add(INFO, code, f"Duplicate submission ({', '.join(reasons)}): the same student also submitted "
                              f"this certificate as {described}.")
        elif category == DUP_SHARED:
            level = INFO if _owner_confirmed(r) else WARN
            note = " The issuer confirms it belongs to this student." if level == INFO else \
                " Check who the certificate really belongs to."
            r.add(level, code, f"Possible shared certificate ({', '.join(reasons)}): also submitted by another "
                               f"student: {described}.{note}")
        else:
            r.add(INFO if _owner_confirmed(r) else WARN, code,
                  f"The same certificate ({', '.join(reasons)}) also appears as {described}; the student name is "
                  "missing on one of them, so check whether they are the same person.")
    for r in results:
        decide(r)


def _owner_confirmed(r: Result) -> bool:
    return any(f.code == "OWNER_MATCH" for f in r.findings)


__all__ = ["Context", "verify", "decide", "finalize_batch", "visual_compare", "split_links",
           "MATCH", "PARTIAL", "MISMATCH", "REVIEW", "GENUINE", "FAKE"]
