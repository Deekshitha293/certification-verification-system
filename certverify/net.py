"""Outbound HTTP with an allowlist.

The app only ever contacts hosts it knows (official certificate issuers, their
asset stores, URL shorteners for redirect resolution and Google Drive). It never
fetches a student-supplied fake domain: that would let anyone point the server
at internal addresses (SSRF) and is unnecessary, because a certificate hosted on
a non-official domain is already the evidence.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; CertificateVerifier/1.0)"
MAX_BYTES = 25 * 1024 * 1024
MAX_REDIRECTS = 5

# Hosts the server may contact (exact host or any subdomain of it).
FETCH_ALLOWLIST = {
    "udemy-certificate.s3.amazonaws.com",
    "udemy.com",
    "ude.my",
    "coursera.org",
    "coursera_assets.s3.amazonaws.com",
    "d3njjcbhbojbot.cloudfront.net",
    "nptel.ac.in",  # NPTEL e-certificates (QR code targets); rate limited in platforms/nptel.py
    "swayam.gov.in",
    "drive.google.com",
    "drive.usercontent.google.com",
    "docs.google.com",
    "bit.ly",
    "tinyurl.com",
    "t.ly",
    "rb.gy",
    "cutt.ly",
    "is.gd",
    "shorturl.at",
    "rebrand.ly",
    "tiny.cc",
    "ow.ly",
    "lnkd.in",
}


class FetchError(Exception):
    """The remote host could not be reached or refused the request."""


@dataclass
class Response:
    url: str
    status: int
    content_type: str
    body: bytes
    location: str = ""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def host_allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return False
    # S3 path-style URLs: s3.amazonaws.com/<bucket>/...
    if host == "s3.amazonaws.com":
        bucket = parts.path.lstrip("/").split("/", 1)[0]
        return f"{bucket}.s3.amazonaws.com" in FETCH_ALLOWLIST
    return any(host == h or host.endswith("." + h) for h in FETCH_ALLOWLIST)


class Fetcher:
    def __init__(self, timeout: int = 15, enabled: bool = True) -> None:
        self.timeout = timeout
        self.enabled = enabled
        self.session = requests.Session()
        retry = Retry(total=2, backoff_factor=0.5, status_forcelist=(429, 502, 503, 504),
                      allowed_methods=("GET", "HEAD"))
        self.session.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=16))
        self.session.headers["User-Agent"] = USER_AGENT

    def get(self, url: str, follow_redirects: bool = True, method: str = "GET") -> Response:
        if not self.enabled:
            raise FetchError("online checks are disabled")
        for _ in range(MAX_REDIRECTS + 1):
            if not host_allowed(url):
                raise FetchError(f"host not allowed: {urlsplit(url).hostname}")
            try:
                with self.session.request(method, url, timeout=self.timeout, stream=True,
                                          allow_redirects=False) as r:
                    location = r.headers.get("Location", "")
                    if r.is_redirect and location:
                        next_url = urljoin(url, location)
                        if not follow_redirects:
                            return Response(url, r.status_code, "", b"", next_url)
                        url = next_url
                        continue
                    body = b""
                    if method != "HEAD":
                        chunks, size = [], 0
                        for chunk in r.iter_content(64 * 1024):
                            size += len(chunk)
                            if size > MAX_BYTES:
                                raise FetchError("response too large")
                            chunks.append(chunk)
                        body = b"".join(chunks)
                    return Response(url, r.status_code, r.headers.get("Content-Type", ""), body)
            except requests.RequestException as exc:
                log.info("fetch failed for %s: %s", urlsplit(url).hostname, exc.__class__.__name__)
                raise FetchError(str(exc)) from exc
        raise FetchError("too many redirects")

    def resolve_redirects(self, url: str) -> list[str]:
        """Follow redirects hop by hop without downloading; stop at the first
        host we are not allowed to contact. Returns the chain of URLs."""
        chain = [url]
        for _ in range(MAX_REDIRECTS):
            if not host_allowed(url):
                break
            resp = self.get(url, follow_redirects=False, method="HEAD")
            if resp.status == 405:
                resp = self.get(url, follow_redirects=False)
            if not resp.location:
                break
            url = resp.location
            chain.append(url)
        return chain
