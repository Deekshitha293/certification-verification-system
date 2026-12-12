"""Recognise certificate links and spot fake verification sites."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

from rapidfuzz import fuzz

# kind values
OFFICIAL = "official"  # on the issuer's real domain
LOOKALIKE = "lookalike"  # pretends to be an issuer -> fake
SHORTENER = "shortener"  # needs redirect resolution
CLOUD_FILE = "cloud_file"  # Google Drive / OneDrive upload
UNKNOWN = "unknown"  # some other website
INVALID = "invalid"


@dataclass(frozen=True)
class Platform:
    key: str
    name: str
    domains: tuple[str, ...]
    brands: tuple[str, ...]
    # Regexes applied to "host + path"; group 1 is the certificate id.
    id_patterns: tuple[str, ...] = ()
    auto_verify: bool = False  # True when we can confirm against the issuer
    # True only after the automatic check was confirmed against the live issuer with
    # real certificates. Unvalidated platforms never produce "Fake" from an issuer
    # answer alone, and never "Genuine" from a parsed web page.
    validated: bool = False


UDEMY_ID = r"(UC-[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}|UC-[A-Za-z0-9]{6,12})"

PLATFORMS: dict[str, Platform] = {
    p.key: p
    for p in [
        Platform("udemy", "Udemy", ("udemy.com", "ude.my", "udemy-certificate.s3.amazonaws.com"),
                 ("udemy",),
                 (r"ude\.my/" + UDEMY_ID, r"udemy\.com/certificate/" + UDEMY_ID,
                  r"udemy-certificate\.s3\.amazonaws\.com/(?:pdf|image)/" + UDEMY_ID),
                 auto_verify=True, validated=True),
        Platform("coursera", "Coursera", ("coursera.org",), ("coursera",),
                 (r"coursera\.org/verify/(?:specialization/|professional-cert/)?([A-Za-z0-9]{6,20})",
                  r"coursera\.org/account/accomplishments/(?:verify|certificate|specialization/certificate|"
                  r"specialization|professional-cert)/([A-Za-z0-9]{6,20})"),
                 auto_verify=True),
        Platform("linkedin", "LinkedIn Learning", ("linkedin.com", "lnkd.in"), ("linkedin",),
                 (r"linkedin\.com/learning/certificates/([A-Za-z0-9]{16,80})",)),
        Platform("credly", "Credly (IBM, AWS, Cisco, Google Cloud badges)",
                 ("credly.com", "youracclaim.com"), ("credly", "acclaim"),
                 (r"credly\.com/badges/([0-9a-fA-F-]{36})", r"youracclaim\.com/badges/([0-9a-fA-F-]{36})")),
        Platform("microsoft", "Microsoft Learn", ("learn.microsoft.com", "microsoft.com"), ("microsoft", "msft"),
                 (r"learn\.microsoft\.com/api/credentials/share/[a-z-]+/[^/]+/([A-Za-z0-9]+)",)),
        Platform("nptel", "NPTEL / SWAYAM", ("nptel.ac.in", "swayam.gov.in"), ("nptel", "swayam"),
                 (r"nptel\.ac\.in/.*?(NPTEL\d{2}[A-Za-z]{2,4}\d{1,4}S\d{5,14})",
                  r"nptel\.ac\.in/.*[?&]q=([A-Za-z0-9]+)"),
                 auto_verify=True),
        Platform("edx", "edX", ("edx.org",), ("edx",),
                 (r"edx\.org/certificates/([0-9a-fA-F]{32})",)),
        Platform("hackerrank", "HackerRank", ("hackerrank.com",), ("hackerrank",),
                 (r"hackerrank\.com/certificates/([0-9a-fA-F]{12,40})",)),
        Platform("simplilearn", "Simplilearn", ("simplilearn.com",), ("simplilearn",)),
        Platform("greatlearning", "Great Learning", ("mygreatlearning.com", "greatlearning.in"),
                 ("greatlearning",)),
        Platform("infosys", "Infosys Springboard", ("onwingspan.com", "infosysapps.com"),
                 ("springboard", "infyspringboard")),
        Platform("cisco", "Cisco Networking Academy", ("netacad.com",), ("netacad",)),
        Platform("google", "Google (Skillshop / Cloud Skills Boost)",
                 ("skillshop.exceedlms.com", "cloudskillsboost.google", "skills.google"),
                 ("skillshop", "cloudskillsboost")),
        Platform("aws", "AWS Skill Builder", ("skillbuilder.aws", "aws.training"), ("skillbuilder",)),
        Platform("freecodecamp", "freeCodeCamp", ("freecodecamp.org",), ("freecodecamp",),
                 (r"freecodecamp\.org/certification/([^?#]+)",)),
    ]
}

SHORTENERS = {"bit.ly", "tinyurl.com", "t.ly", "rb.gy", "cutt.ly", "is.gd", "shorturl.at",
              "rebrand.ly", "tiny.cc", "ow.ly", "goo.gl", "t.co", "s.id", "shorte.st"}
CLOUD_HOSTS = {"drive.google.com": "Google Drive", "docs.google.com": "Google Drive",
               "1drv.ms": "OneDrive", "onedrive.live.com": "OneDrive", "sharepoint.com": "OneDrive/SharePoint",
               "dropbox.com": "Dropbox"}

# Generic words that make an unknown site look like a certificate "verification" portal.
_VERIFY_WORDS = ("verify", "verification", "certificate", "certificates", "cert", "credential")

URL_RE = re.compile(
    r"(?:https?://[^\s<>\"'()]+|(?:www\.)?(?:ude\.my|udemy\.com|coursera\.org|linkedin\.com/learning|"
    r"credly\.com|learn\.microsoft\.com|nptel\.ac\.in|edx\.org|hackerrank\.com)/[^\s<>\"'()]+)",
    re.IGNORECASE,
)


@dataclass
class LinkInfo:
    url: str
    host: str
    kind: str
    platform: str = ""
    certificate_id: str = ""
    reason: str = ""
    cloud_service: str = ""


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def normalize_url(raw: str) -> str:
    url = (raw or "").strip().strip(".,;)]}>\"'")
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url
    return url


def extract_urls(text: str) -> list[str]:
    seen: list[str] = []
    for m in URL_RE.finditer(text or ""):
        url = normalize_url(m.group(0))
        if url and url not in seen:
            seen.append(url)
    return seen


def platform_for_host(host: str) -> Platform | None:
    for p in PLATFORMS.values():
        if any(_host_matches(host, d) for d in p.domains):
            return p
    return None


def _brand_in_host(host: str) -> Platform | None:
    """Detect hosts that imitate an issuer, e.g. udemy-certificates.in or c0ursera.net."""
    labels = re.split(r"[.\-_]", host.replace("0", "o").replace("1", "l"))
    joined = host.replace("0", "o").replace("1", "l").replace("-", "").replace(".", "")
    for p in PLATFORMS.values():
        for brand in p.brands:
            if len(brand) < 5:  # short brands (edx, msft): avoid matching inside other words
                if any(lb == brand or lb.startswith(brand) or lb.endswith(brand) for lb in labels):
                    return p
                continue
            if brand in joined:
                return p
            if len(brand) >= 5 and any(len(lb) >= 4 and fuzz.ratio(brand, lb) >= 80 for lb in labels):
                return p
    return None


def match_certificate_id(platform: Platform, url: str) -> str:
    parts = urlsplit(url)
    target = f"{(parts.hostname or '').lower()}{unquote(parts.path)}"
    if parts.query:
        target += "?" + parts.query
    for pattern in platform.id_patterns:
        m = re.search(pattern, target, re.IGNORECASE)
        if m:
            cid = m.group(1).rstrip("/")
            return cid.upper() if platform.key == "coursera" else cid
    return ""


def classify(raw_url: str) -> LinkInfo:
    url = normalize_url(raw_url)
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return LinkInfo(raw_url, "", INVALID, reason="This is not a valid web link.")
    if not host or "." not in host:
        return LinkInfo(url, host, INVALID, reason="This is not a valid web link.")

    try:
        ipaddress.ip_address(host)
        return LinkInfo(url, host, LOOKALIKE,
                        reason="The link points to a raw IP address, not an official certificate site.")
    except ValueError:
        pass

    if "xn--" in host:
        return LinkInfo(url, host, LOOKALIKE,
                        reason="The link uses look-alike (international) characters to imitate a real website.")

    platform = platform_for_host(host)
    if platform:
        cid = match_certificate_id(platform, url)
        return LinkInfo(url, host, OFFICIAL, platform.key, cid)

    if host in SHORTENERS:
        return LinkInfo(url, host, SHORTENER, reason="Shortened link; it hides the real destination.")

    for cloud_host, service in CLOUD_HOSTS.items():
        if _host_matches(host, cloud_host):
            return LinkInfo(url, host, CLOUD_FILE, cloud_service=service)

    imitated = _brand_in_host(host)
    if imitated:
        return LinkInfo(url, host, LOOKALIKE, imitated.key,
                        reason=f"'{host}' is not {imitated.name}'s official website "
                               f"({', '.join(imitated.domains[:2])}). It imitates {imitated.name}.")

    path = unquote(parts.path + "?" + parts.query).lower()
    for p in PLATFORMS.values():
        if any(b in path for b in p.brands) or (p.key == "udemy" and re.search(r"uc-[0-9a-f]{8}-", path)):
            return LinkInfo(url, host, LOOKALIKE, p.key,
                            reason=f"The link claims to show a {p.name} certificate but is hosted on "
                                   f"'{host}', which is not {p.name}.")

    looks_like_portal = any(w in host or w in path for w in _VERIFY_WORDS)
    reason = ("Unrecognised 'certificate verification' website." if looks_like_portal
              else "Link is not on a recognised certificate issuer's website.")
    return LinkInfo(url, host, UNKNOWN, reason=reason)


def google_drive_file_id(url: str) -> str:
    parts = urlsplit(url)
    m = re.search(r"/d/([A-Za-z0-9_-]{10,})", parts.path)
    if m:
        return m.group(1)
    ids = parse_qs(parts.query).get("id")
    return ids[0] if ids else ""


def official_url(platform: str, certificate_id: str) -> str:
    if not certificate_id:
        return ""
    if platform == "udemy":
        return f"https://www.udemy.com/certificate/{certificate_id}/"
    if platform == "coursera":
        return f"https://www.coursera.org/verify/{certificate_id}"
    return ""
