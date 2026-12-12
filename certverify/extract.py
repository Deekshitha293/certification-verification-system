"""Read an uploaded certificate (PDF or image): text, links, QR codes, metadata."""

from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import subprocess
import threading
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageOps

from .links import extract_urls

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = 60_000_000  # refuse decompression bombs
MAX_PDF_PAGES = 3
OCR_WIDTH = 2000

PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
SUPPORTED_EXT = PDF_EXT | IMAGE_EXT


class ExtractError(Exception):
    """The file could not be read as a certificate."""


@dataclass
class Extracted:
    kind: str  # "pdf" | "image"
    text_layer: str = ""  # selectable text inside a PDF
    ocr_text: str = ""
    images: list[np.ndarray] = field(default_factory=list)  # BGR page images
    urls: list[tuple[str, str]] = field(default_factory=list)  # (url, where found)
    metadata: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    sha256: str = ""

    @property
    def text(self) -> str:
        return "\n".join(t for t in (self.text_layer, self.ocr_text) if t)

    def add_url(self, url: str, where: str) -> None:
        if url and all(url != u for u, _ in self.urls):
            self.urls.append((url, where))


def _windows_tesseract_paths() -> list[str]:
    """Where the Windows installers (e.g. UB Mannheim) put tesseract.exe."""
    roots = [os.environ.get("PROGRAMFILES", r"C:\Program Files"),
             os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs") if os.environ.get("LOCALAPPDATA") else "",
             os.environ.get("LOCALAPPDATA", ""),
             r"C:\Program Files", r"C:\Program Files (x86)"]
    return [os.path.join(r, "Tesseract-OCR", "tesseract.exe") for r in roots if r]


def tesseract_cmd() -> str | None:
    """Find the local Tesseract binary: TESSERACT_CMD, PATH, or the usual Windows install folder."""
    configured = os.environ.get("TESSERACT_CMD")
    if configured:
        return configured if os.path.isfile(configured) else shutil.which(configured)
    found = shutil.which("tesseract")
    if found:
        return found
    if os.name == "nt":
        return next((p for p in _windows_tesseract_paths() if os.path.isfile(p)), None)
    return None


def tesseract_version() -> str:
    cmd = tesseract_cmd()
    if not cmd:
        return ""
    try:
        proc = subprocess.run([cmd, "--version"], capture_output=True, timeout=20, check=False,
                              creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = (proc.stdout or proc.stderr).decode("utf-8", errors="replace").splitlines()
    return out[0].strip() if out else ""


def tesseract_available() -> bool:
    return tesseract_cmd() is not None


# PDFium (the PDF renderer) is not thread-safe: every use goes through this lock.
PDFIUM_LOCK = threading.RLock()

# Tesseract's OpenMP threads busy-wait and starve each other when several OCR
# processes run at once, so: one thread per process, at most one process per CPU.
_OCR_ENV = {**os.environ, "OMP_THREAD_LIMIT": "1"}
# On Windows, do not flash a console window for every OCR run.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_OCR_SLOTS = threading.BoundedSemaphore(max(1, os.cpu_count() or 1))


def ocr(image: np.ndarray, psm: int = 4) -> str:
    """Run Tesseract on a BGR or grayscale image."""
    cmd = tesseract_cmd()
    if not cmd:
        return ""
    ok, png = cv2.imencode(".png", image)
    if not ok:
        return ""
    try:
        with _OCR_SLOTS:
            proc = subprocess.run(
                [cmd, "stdin", "stdout", "--psm", str(psm), "-l", "eng"],
                input=png.tobytes(), capture_output=True, timeout=90, check=False, env=_OCR_ENV,
                creationflags=_NO_WINDOW,
            )
    except (subprocess.TimeoutExpired, OSError):
        log.warning("tesseract timed out")
        return ""
    return proc.stdout.decode("utf-8", errors="replace")


def scale_to_width(image: np.ndarray, width: int) -> np.ndarray:
    h, w = image.shape[:2]
    if w == width:
        return image
    factor = width / w
    interp = cv2.INTER_CUBIC if factor > 1 else cv2.INTER_AREA
    return cv2.resize(image, (width, max(1, int(h * factor))), interpolation=interp)


def decode_qr(image: np.ndarray) -> list[str]:
    detector = cv2.QRCodeDetector()
    found: list[str] = []
    for candidate in (image, scale_to_width(image, 1200)):
        try:
            ok, values, _, _ = detector.detectAndDecodeMulti(candidate)
        except cv2.error:
            continue
        if ok:
            found.extend(v for v in values if v and v not in found)
        if found:
            break
    return found


def _pil_to_bgr(img: Image.Image) -> np.ndarray:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        background = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(background, img)
    return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)


def _read_pdf(data: bytes, out: Extracted) -> None:
    import pypdfium2 as pdfium
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        meta = reader.metadata or {}
        for key in ("/Producer", "/Creator", "/Author", "/Title", "/CreationDate", "/ModDate"):
            value = meta.get(key)
            if value:
                out.metadata[key.strip("/")] = str(value)[:200]
        texts = []
        for page in reader.pages[:MAX_PDF_PAGES]:
            texts.append(page.extract_text() or "")
            for annot in page.get("/Annots") or []:
                obj = annot.get_object()
                action = obj.get("/A")
                uri = action.get_object().get("/URI") if action else None
                if uri:
                    out.add_url(str(uri), "link inside the PDF")
        out.text_layer = "\n".join(texts).strip()
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise ExtractError(f"The PDF could not be read ({exc.__class__.__name__}).") from exc

    with PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            raise ExtractError("The PDF could not be opened.") from exc
        try:
            pages = []
            for i in range(min(len(pdf), MAX_PDF_PAGES)):
                page = pdf[i]
                width_pt = page.get_width() or 800
                scale = min(4.0, max(1.0, OCR_WIDTH / width_pt))
                pages.append(page.render(scale=scale).to_pil())
        finally:
            pdf.close()
    out.images.extend(_pil_to_bgr(p) for p in pages)


def _read_image(data: bytes, out: Extracted) -> None:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ExtractError("The image could not be read.") from exc
    software = img.getexif().get(0x0131)  # EXIF "Software"
    if software:
        out.metadata["Software"] = str(software)[:200]
    out.images.append(_pil_to_bgr(img))


def first_page_image(file_name: str, data: bytes, width: int = 1600) -> np.ndarray | None:
    """Render only the first page (no OCR): used for duplicate confirmation."""
    try:
        if data[:5] == b"%PDF-" or file_name.lower().endswith(".pdf"):
            import pypdfium2 as pdfium

            with PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
                try:
                    page = pdf[0]
                    img = page.render(scale=min(4.0, width / max(1, page.get_width()))).to_pil()
                finally:
                    pdf.close()
        else:
            img = Image.open(io.BytesIO(data))
            img.load()
        return _pil_to_bgr(img)
    except Exception:  # unreadable file: simply not comparable
        return None


def image_hash(image: np.ndarray) -> str:
    """64-hex-digit difference hash of a page. Similar pages have similar hashes,
    but certificates from the same template can too, so a close hash is only a
    hint that is confirmed pixel by pixel before anything is called a duplicate."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    small = cv2.resize(gray, (17, 16), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):064x}"


def hash_distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def extract(file_name: str, data: bytes) -> Extracted:
    out = _extract(file_name, data)
    out.sha256 = hashlib.sha256(data).hexdigest()
    return out


def _extract(file_name: str, data: bytes) -> Extracted:
    name = (file_name or "").lower()
    ext = name[name.rfind("."):] if "." in name else ""
    if data[:5] == b"%PDF-" or ext in PDF_EXT:
        out = Extracted("pdf")
        _read_pdf(data, out)
    elif ext in IMAGE_EXT or ext == "":
        out = Extracted("image")
        _read_image(data, out)
    else:
        raise ExtractError(f"Unsupported file type '{ext}'. Upload a PDF or an image.")

    for page in out.images:
        for value in decode_qr(page):
            out.add_url(value.strip(), "QR code")

    if not out.text_layer or len(out.text_layer) < 40:
        if tesseract_available():
            texts = []
            for page in out.images:
                ocr_input = scale_to_width(page, OCR_WIDTH)
                texts.append(ocr(ocr_input, psm=4))
                texts.append(ocr(ocr_input, psm=11))
            out.ocr_text = "\n".join(texts)
        else:
            out.notes.append("OCR is not installed on the server, so text in images could not be read.")

    for url in extract_urls(out.text_layer):
        out.add_url(url, PRINTED)
    for url in extract_urls(out.ocr_text):
        out.add_url(url, PRINTED_OCR)
    return out


PRINTED = "printed on the certificate"
PRINTED_OCR = "printed on the certificate (read by OCR)"
