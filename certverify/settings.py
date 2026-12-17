"""Institution settings, editable by administrators (stored in the database).

This installation is built for B.N.M. Institute of Technology, so the
institution name and address default to BNMIT; department, academic year and
logo are set in the first-run wizard and appear on screens and reports.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, UnidentifiedImageError

RETENTION_CHOICES = {
    "finalize": "Delete when the batch is finalized (report downloaded)",
    "7": "Delete after 7 days",
    "30": "Delete after 30 days",
    "90": "Delete after 90 days (recommended)",
    "keep": "Keep until I delete them",
}
DEFAULTS = {
    "institution_name": "B.N.M. Institute of Technology",
    "institution_address": "Bengaluru-560070",
    "department": "",
    "academic_year": "",
    "retention": "90",
    "has_logo": "",
    "setup_complete": "",
}
MAX_LOGO_BYTES = 2 * 1024 * 1024
LOGO_NAME = "logo.png"


def load(db) -> dict[str, str]:  # noqa: ANN001
    return {**DEFAULTS, **db.get_settings()}


def branding_dir(data_dir: str) -> Path:
    return Path(data_dir) / "branding"


def logo_path(data_dir: str) -> Path:
    return branding_dir(data_dir) / LOGO_NAME


class LogoError(ValueError):
    pass


def save_logo(data_dir: str, data: bytes) -> None:
    """Validate an uploaded logo and store it re-encoded as a small PNG.
    Re-encoding drops anything that is not pixels (scripts in SVG, metadata...)."""
    if len(data) > MAX_LOGO_BYTES:
        raise LogoError("The logo must be smaller than 2 MB.")
    try:
        Image.MAX_IMAGE_PIXELS = 25_000_000
        img = Image.open(io.BytesIO(data))
        if img.format not in ("PNG", "JPEG", "WEBP", "BMP", "GIF"):
            raise LogoError("Upload the logo as a PNG or JPG picture.")
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise LogoError("The logo could not be read. Upload a PNG or JPG picture.") from exc
    img = img.convert("RGBA")
    img.thumbnail((600, 600))
    path = logo_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(buf.getvalue())
    tmp.replace(path)


def remove_logo(data_dir: str) -> None:
    logo_path(data_dir).unlink(missing_ok=True)


def read_logo(data_dir: str) -> bytes | None:
    path = logo_path(data_dir)
    return path.read_bytes() if path.is_file() else None
