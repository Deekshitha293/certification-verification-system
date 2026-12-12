"""Person-name and text comparison that tolerates OCR noise, initials and order.

Indian names in particular are written in many orders ("R. Deekshitha",
"Deekshitha Ramesh", "DEEKSHITHA R"), so a plain string compare would wrongly
accuse genuine students. The rules here are deliberately conservative: only a
clear mismatch is reported as a mismatch.
"""

from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

MATCH = "match"
PARTIAL = "partial"
MISMATCH = "mismatch"
UNKNOWN = "unknown"

_HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt", "kumari", "km"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-zA-Z0-9]+", " ", text).lower()
    return re.sub(r"\s+", " ", text).strip()


def name_tokens(name: str) -> list[str]:
    return [t for t in normalize(name).split() if t not in _HONORIFICS and not t.isdigit()]


def _token_covered(token: str, others: list[str]) -> bool:
    if len(token) == 1:
        return any(o.startswith(token) for o in others)
    return any(
        (len(o) == 1 and token.startswith(o)) or fuzz.ratio(token, o) >= 85 for o in others
    )


def compare_names(a: str, b: str) -> str:
    """Compare two person names. Returns MATCH, PARTIAL, MISMATCH or UNKNOWN."""
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return UNKNOWN
    ja, jb = " ".join(ta), " ".join(tb)
    if ja == jb or fuzz.token_sort_ratio(ja, jb) >= 92:
        return MATCH

    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    full_words = [t for t in short if len(t) > 1]
    if full_words and all(_token_covered(t, long_) for t in short):
        # Every part of the shorter name is present in the longer one.
        if len(full_words) >= 2 or (len(short) >= 2 and len(long_) <= 3):
            return MATCH
        return PARTIAL

    if fuzz.token_set_ratio(ja, jb) >= 80 or any(
        len(t) > 2 and _token_covered(t, long_) for t in short
    ):
        return PARTIAL
    return MISMATCH


def best_line_similarity(needle: str, text: str) -> float:
    """How well `needle` appears in `text` (0-100), robust to OCR line splits."""
    n = normalize(needle)
    if not n:
        return 0.0
    lines = [normalize(line) for line in (text or "").splitlines() if line.strip()]
    best = 0.0
    for i, line in enumerate(lines):
        best = max(best, fuzz.ratio(n, line))
        if i + 1 < len(lines):  # titles are often wrapped over two lines
            best = max(best, fuzz.ratio(n, f"{line} {lines[i + 1]}"))
    whole = normalize(text)
    if len(n) >= 6 and whole:
        best = max(best, fuzz.partial_ratio(n, whole) - 3)
    return best


def looks_like_person_name(text: str) -> bool:
    tokens = name_tokens(text)
    return 1 <= len(tokens) <= 5 and all(t.isalpha() for t in tokens) and len("".join(tokens)) >= 3
