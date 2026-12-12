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
from .extract import PRINTED_OCR, Extracted, ExtractError, extract
from .models import FAIL, FAKE, GENUINE, INFO, PASS, REVIEW, WARN, Record, Result, Submission
from .names import MATCH, MISMATCH, PARTIAL, best_line_similarity, compare_names, normalize
from .net import Fetcher, FetchError
from .platforms import FOUND, NOT_FOUND, Lookup, coursera, udemy

log = logging.getLogger(__name__)

EDITING_TOOLS = (
    "canva", "photoshop", "illustrator", "gimp", "inkscape", "ilovepdf", "smallpdf", "sejda",
    "pdfescape", "pdf-xchange", "phantompdf", "nitro", "wondershare", "pdfelement", "libreoffice",
    "openoffice", "microsoft® word", "microsoft word", "wps", "google docs", "paint.net", "picsart",
    "pixlr", "snapseed", "fotor", "photopea", "coreldraw", "affinity", "pdf24", "foxit editor",
)
# Warnings that stop mattering once the issuer has confirmed the content.
_SOFT_WARNINGS = {"EDITED_WITH", "TEXT_LAYER", "VISUAL_DIFF", "ID_MISMATCH", "UNKNOWN_LINK"}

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
    return ""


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

    platform = next((c.platform for c in candidates if c.cid), "") or next(
        (c.platform for c in candidates), "") or text_platform
    r.platform = _platform_name(platform) if platform else ""
    if ex and platform == "udemy" and ex.kind == "pdf" and len(ex.text_layer) > 40:
        r.add(WARN, "TEXT_LAYER", "Genuine Udemy PDFs contain only a picture, but this PDF has typed, "
                                  "editable text: typical of a certificate re-created in an editor.")

    ids = [c for c in candidates if c.cid and c.platform == platform]
    if not platform:
        if not found_links:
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
        return

    if lookup.image is not None:
        artifacts["official_image"] = lookup.image
    _compare_with_official(platform, lookup, ex, sub, ctx, r, chosen)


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

    if sub.claimed_course and official.course and \
            fuzz.token_set_ratio(normalize(sub.claimed_course), normalize(official.course)) < 50:
        r.add(WARN, "COURSE_CLAIM", f"The student said the course is '{sub.claimed_course}', but the "
                                    f"certificate is for '{official.course}'.")


def _compare_file_content(platform: str, official: Record, on_cert: Record, ex: Extracted,
                          lookup: Lookup, ctx: Context, r: Result, chosen: _Candidate) -> None:
    text = ex.text
    if official.name:
        sim = best_line_similarity(official.name, text)
        cert_vs_official = compare_names(on_cert.name, official.name) if on_cert.name else None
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
    warns = [f for f in r.findings if f.level == WARN]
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


def finalize_batch(results: list[Result],
                   history: Callable[[str, str], list[dict]] | None = None) -> None:
    """Cross-checks that need the whole batch: the same certificate submitted twice."""
    groups: dict[tuple[str, str], list[Result]] = {}
    for r in results:
        if r.certificate_id:
            groups.setdefault((r.platform, r.certificate_id), []).append(r)
    for (platform, cid), items in groups.items():
        if len(items) > 1:
            for r in items:
                others = [o for o in items if o is not r]
                described = ", ".join(f"{o.source}" + (f" ({o.student_name})" if o.student_name else "")
                                      for o in others)
                different_people = any(o.student_name and r.student_name and
                                       compare_names(o.student_name, r.student_name) == MISMATCH for o in others)
                if different_people and not _owner_confirmed(r):
                    r.add(WARN, "DUPLICATE",
                          f"The same certificate was also submitted by another student: {described}.")
                else:
                    r.add(INFO, "DUPLICATE", f"The same certificate also appears in: {described}.")
        if history:
            for r in items:
                for prev in history(platform, cid):
                    if prev.get("student_name") and r.student_name and \
                            compare_names(prev["student_name"], r.student_name) == MISMATCH:
                        msg = (f"This certificate was submitted earlier by '{prev['student_name']}' "
                               f"(batch of {prev.get('created_at', '')[:10]}).")
                        r.add(INFO if _owner_confirmed(r) else WARN, "SEEN_BEFORE", msg)
                        break
    for r in results:
        decide(r)


def _owner_confirmed(r: Result) -> bool:
    return any(f.code == "OWNER_MATCH" for f in r.findings)


__all__ = ["Context", "verify", "decide", "finalize_batch", "visual_compare", "split_links",
           "MATCH", "PARTIAL", "MISMATCH", "REVIEW", "GENUINE", "FAKE"]
