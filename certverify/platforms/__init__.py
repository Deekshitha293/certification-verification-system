"""Issuer-specific lookups that confirm a certificate against the official source."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..models import Record

FOUND = "found"
NOT_FOUND = "not_found"
UNAVAILABLE = "unavailable"  # issuer could not be reached / gave an unclear answer


@dataclass
class Lookup:
    status: str
    record: Record = field(default_factory=Record)
    url: str = ""  # page a human can open to double-check
    detail: str = ""
    image: np.ndarray | None = None  # official certificate image, when available
    page_text: str = ""  # official page text, for name searches
    file_sha256: str = ""  # sha256 of the official file, when the issuer served a file
    kind: str = ""  # "image" | "document" | "page"
