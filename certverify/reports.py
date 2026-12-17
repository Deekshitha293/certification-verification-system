"""Downloadable reports: Excel, CSV, PDF summary and per-certificate PDF."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape

from .models import FAKE, GENUINE, REVIEW, STATUS_LABELS

COLUMNS = [
    ("#", lambda r: r["index"] + 1),
    ("Source", lambda r: r["source"]),
    ("Student name", lambda r: r["student_name"]),
    ("Roll number", lambda r: r["roll_number"]),
    ("Email", lambda r: r["student_email"]),
    ("Final status", lambda r: STATUS_LABELS.get(r["status"], r["status"] or "")),
    ("Reason", lambda r: r["summary"]),
    ("Automatic result", lambda r: STATUS_LABELS.get(r["auto_status"], r["auto_status"] or "")),
    ("Teacher decision", lambda r: STATUS_LABELS.get(r["review_status"], "") if r.get("review_status") else ""),
    ("Teacher note", lambda r: r.get("review_note", "")),
    ("Reviewed by", lambda r: r.get("reviewed_by", "")),
    ("Platform", lambda r: r["platform"]),
    ("Certificate ID", lambda r: r["certificate_id"]),
    ("Issued to (official record)", lambda r: (r.get("official") or {}).get("name", "")),
    ("Course (official record)", lambda r: (r.get("official") or {}).get("course", "")),
    ("Completion date", lambda r: (r.get("official") or {}).get("date", "")),
    ("Verification link", lambda r: r["verification_url"] or r["input_link"]),
    ("Submitted link", lambda r: r["input_link"]),
    ("File", lambda r: r["file_name"]),
    ("All checks", lambda r: "\n".join(f"[{f['level'].upper()}] {f['message']}" for f in r["findings"])),
]

COLORS = {GENUINE: "C6EFCE", FAKE: "FFC7CE", REVIEW: "FFEB9C"}
TEXT_COLORS = {GENUINE: "006100", FAKE: "9C0006", REVIEW: "7F6000"}


def _rows(results: list[dict[str, Any]]) -> list[list[Any]]:
    return [[fn(r) for _, fn in COLUMNS] for r in results]


def _counts(results: list[dict[str, Any]]) -> dict[str, int]:
    counts = {GENUINE: 0, FAKE: 0, REVIEW: 0}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return counts


def to_csv(results: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([c for c, _ in COLUMNS])
    for row in _rows(results):
        writer.writerow([_safe_cell(v) for v in row])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel opens it as UTF-8


def _safe_cell(value: Any) -> Any:
    """Stop spreadsheet formula injection from student-supplied text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def institution_lines(site: dict | None, job: dict[str, Any] | None = None) -> list[str]:
    """Institution / department / class lines for report headers (all optional)."""
    site = site or {}
    name = site.get("institution_name", "")
    if name and site.get("institution_address"):
        name = f"{name}, {site['institution_address']}"
    lines = [name]
    dept = " · ".join(x for x in (site.get("department", ""), site.get("academic_year", "")) if x)
    lines.append(dept)
    if job and job.get("class_section"):
        lines.append(f"Class / section: {job['class_section']}")
    return [ln for ln in lines if ln]


def to_xlsx(results: list[dict[str, Any]], job: dict[str, Any], site: dict | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    ws.append([c for c, _ in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    status_col = [c for c, _ in COLUMNS].index("Final status") + 1
    link_col = [c for c, _ in COLUMNS].index("Verification link") + 1
    for r, row in zip(results, _rows(results), strict=True):
        ws.append([_safe_cell(v) for v in row])
        line = ws.max_row
        status_cell = ws.cell(line, status_col)
        status_cell.fill = PatternFill("solid", fgColor=COLORS.get(r["status"], "FFFFFF"))
        status_cell.font = Font(bold=True, color=TEXT_COLORS.get(r["status"], "000000"))
        link = ws.cell(line, link_col)
        if isinstance(link.value, str) and link.value.startswith("https://"):
            link.hyperlink = link.value
            link.font = Font(color="0563C1", underline="single")
        for cell in ws[line]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    widths = [5, 22, 24, 14, 26, 13, 60, 14, 14, 30, 18, 14, 42, 24, 40, 16, 45, 45, 28, 90]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions

    summary = wb.create_sheet("Summary")
    counts = _counts(results)
    summary.append(["Certificate verification report"])
    summary["A1"].font = Font(bold=True, size=14)
    for line in institution_lines(site, job):
        summary.append([line])
    if job.get("is_demo"):
        summary.append(["DEMO DATA - synthetic examples, not real students"])
    summary.append(["Batch", job.get("title", "")])
    summary.append(["Checked on (UTC)", job.get("created_at", "")])
    summary.append([])
    summary.append(["Total", len(results)])
    for status in (GENUINE, FAKE, REVIEW):
        summary.append([STATUS_LABELS[status], counts.get(status, 0)])
        summary.cell(summary.max_row, 1).fill = PatternFill("solid", fgColor=COLORS[status])
    summary.append(["Decided by a teacher", sum(1 for r in results if r.get("review_status"))])
    if job.get("notes"):
        summary.append([])
        summary.append(["Notes"])
        for note in job["notes"]:
            summary.append([note])
    summary.column_dimensions["A"].width = 30
    summary.column_dimensions["B"].width = 50

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ PDF

def _pdf_styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=base["Title"], fontSize=18, spaceAfter=6),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontSize=13, spaceBefore=10),
        "body": ParagraphStyle("b", parent=base["BodyText"], fontSize=9, leading=12),
        "small": ParagraphStyle("s", parent=base["BodyText"], fontSize=7.5, leading=9.5),
        "muted": ParagraphStyle("m", parent=base["BodyText"], fontSize=8, textColor=colors.HexColor("#555555")),
        "demo": ParagraphStyle("d", parent=base["BodyText"], fontSize=10, textColor=colors.HexColor("#B00000")),
    }


def _p(text: Any, style) -> Any:
    from reportlab.platypus import Paragraph

    return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def _status_color(status: str):
    from reportlab.lib import colors

    return colors.HexColor("#" + COLORS.get(status, "FFFFFF"))


def _header(st: dict, title: str, job: dict[str, Any], site: dict | None, logo: bytes | None,
            width_mm: float) -> list[Any]:
    """Logo + institution name + department/year + class, then the report title."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Spacer, Table, TableStyle

    lines = institution_lines(site, job)
    text = [_p(lines[0], st["h2"])] + [_p(ln, st["muted"]) for ln in lines[1:]] if lines else []
    out: list[Any] = []
    if logo or text:
        cells: list[Any] = []
        widths: list[float] = []
        if logo:
            img = Image(io.BytesIO(logo))
            ratio = img.imageWidth / max(1, img.imageHeight)
            h = 18 * mm
            img.drawHeight, img.drawWidth = h, min(h * ratio, 45 * mm)
            cells.append(img)
            widths.append(img.drawWidth + 4 * mm)
        cells.append(text or "")
        widths.append(width_mm * mm - sum(widths))
        t = Table([cells], colWidths=widths)
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        out += [t, Spacer(1, 4)]
    out.append(_p(title, st["title"]))
    if job.get("is_demo"):
        out.append(_p("DEMO DATA - synthetic examples, not real students or real certificates.", st["demo"]))
    return out


def to_pdf(results: list[dict[str, Any]], job: dict[str, Any], site: dict | None = None,
           logo: bytes | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle

    st = _pdf_styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title="Certificate verification report")
    counts = _counts(results)
    story: list[Any] = [
        *_header(st, "Certificate verification report", job, site, logo, 273),
        _p(f"{job.get('title', '')} · checked {job.get('created_at', '')[:16].replace('T', ' ')} UTC", st["muted"]),
        Spacer(1, 6),
    ]
    summary = Table([["Total", "Genuine", "Fake", "Needs review"],
                     [len(results), counts[GENUINE], counts[FAKE], counts[REVIEW]]],
                    colWidths=[35 * mm] * 4)
    summary.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTSIZE", (0, 1), (-1, 1), 14), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (1, 1), (1, 1), _status_color(GENUINE)),
        ("BACKGROUND", (2, 1), (2, 1), _status_color(FAKE)),
        ("BACKGROUND", (3, 1), (3, 1), _status_color(REVIEW)),
    ]))
    story += [summary, Spacer(1, 10)]

    header = ["#", "Student", "Source", "Final status", "Reason", "Platform / ID", "Issued to"]
    data = [header]
    for r in results:
        official = r.get("official") or {}
        data.append([
            r["index"] + 1,
            _p(r["student_name"] + (f"\n{r['roll_number']}" if r["roll_number"] else ""), st["small"]),
            _p(r["source"], st["small"]),
            _p(STATUS_LABELS.get(r["status"], r["status"]) + (" (teacher)" if r.get("review_status") else ""),
               st["small"]),
            _p(r["summary"] + (f"\nTeacher: {r['review_note']}" if r.get("review_note") else ""), st["small"]),
            _p(f"{r['platform']}\n{r['certificate_id']}", st["small"]),
            _p(official.get("name", ""), st["small"]),
        ])
    table = Table(data, colWidths=[9 * mm, 38 * mm, 34 * mm, 22 * mm, 95 * mm, 46 * mm, 30 * mm], repeatRows=1)
    style = [
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, 0), 8),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#BBBBBB")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("FONTSIZE", (0, 1), (0, -1), 7.5),
    ]
    for i, r in enumerate(results, 1):
        style.append(("BACKGROUND", (3, i), (3, i), _status_color(r["status"])))
    table.setStyle(TableStyle(style))
    story.append(table)
    doc.build(story)
    return buf.getvalue()


def item_pdf(r: dict[str, Any], job: dict[str, Any], site: dict | None = None, logo: bytes | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle

    st = _pdf_styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title="Certificate verification")
    official = r.get("official") or {}
    label = STATUS_LABELS.get(r["status"], r["status"])
    lines = [[_p(f"Result: {label}", st["h2"])], [_p(r["summary"], st["body"])]]
    if r.get("review_status"):
        auto = STATUS_LABELS.get(r.get("auto_status"), "")
        lines.append([_p(f"Decided by teacher {r.get('reviewed_by', '')} on {r.get('reviewed_at', '')[:10]} "
                         f"(automatic result: {auto}). {r.get('review_note', '')}", st["body"])])
    banner = Table(lines, colWidths=[178 * mm])
    banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _status_color(r["status"])),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, -1), (-1, -1), 8)]))
    details = [
        ["Student name", r["student_name"]], ["Roll number", r["roll_number"]], ["Email", r["student_email"]],
        ["Source", r["source"]], ["Platform", r["platform"]], ["Certificate ID", r["certificate_id"]],
        ["Issued to (official)", official.get("name", "")], ["Course (official)", official.get("course", "")],
        ["Completion date", official.get("date", "")],
        ["Verification link", r["verification_url"] or r["input_link"]],
    ]
    details = [[_p(k, st["body"]), _p(v, st["body"])] for k, v in details if v]
    info = Table(details, colWidths=[45 * mm, 133 * mm])
    info.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#BBBBBB")),
                              ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F4F7")),
                              ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    marks = {"pass": "OK", "fail": "FAKE", "review": "CHECK", "info": "Note"}
    checks = [[_p(marks.get(f["level"], f["level"]), st["body"]), _p(f["message"], st["body"])]
              for f in r["findings"]]
    story: list[Any] = [*_header(st, "Certificate verification", job, site, logo, 178),
                        _p(f"Checked {job.get('created_at', '')[:16].replace('T', ' ')} UTC · "
                           f"generated {datetime.now().strftime('%Y-%m-%d %H:%M')}", st["muted"]),
                        Spacer(1, 8), banner, Spacer(1, 10), info]
    if checks:
        table = Table(checks, colWidths=[18 * mm, 160 * mm])
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#BBBBBB")),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [_p("Checks performed", st["h2"]), table]
    doc.build(story)
    return buf.getvalue()


def class_summary_pdf(results: list[dict[str, Any]], job: dict[str, Any], site: dict | None = None,
                      logo: bytes | None = None) -> bytes:
    """One printable page per class: who submitted what and the final decision."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle

    st = _pdf_styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title="Class certificate summary")
    counts = _counts(results)
    rows = sorted(results, key=lambda r: ((r.get("roll_number") or "~").lower(), (r["student_name"] or "").lower()))
    data = [["#", "Roll no.", "Student", "Platform / course", "Result", "Note"]]
    for i, r in enumerate(rows, 1):
        official = r.get("official") or {}
        course = official.get("course", "") or (r.get("on_certificate") or {}).get("course", "")
        note = r.get("review_note") or r["summary"]
        data.append([i, _p(r.get("roll_number", ""), st["small"]), _p(r["student_name"] or r["source"], st["small"]),
                     _p(f"{r['platform']}\n{course}".strip(), st["small"]),
                     _p(STATUS_LABELS.get(r["status"], r["status"] or "")
                        + (" (teacher)" if r.get("review_status") else ""), st["small"]),
                     _p(note[:220], st["small"])])
    table = Table(data, colWidths=[8 * mm, 28 * mm, 38 * mm, 40 * mm, 22 * mm, 46 * mm], repeatRows=1)
    style = [("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
             ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8ECF2"))]
    for i, r in enumerate(rows, 1):
        style.append(("BACKGROUND", (4, i), (4, i), _status_color(r["status"])))
    table.setStyle(TableStyle(style))
    finalized = job.get("finalized_at") or ""
    story: list[Any] = [
        *_header(st, "Class certificate summary", job, site, logo, 182),
        _p(f"Batch: {job.get('title', '')}", st["body"]),
        _p(f"Total {len(results)} · Genuine {counts[GENUINE]} · Fake {counts[FAKE]} · "
           f"Needs review {counts[REVIEW]}" + (f" · Finalized {finalized[:10]}" if finalized else ""), st["body"]),
        Spacer(1, 6), table, Spacer(1, 18),
        _p("Verified by: ______________________________     Signature: ____________________     "
           "Date: ______________", st["body"]),
    ]
    doc.build(story)
    return buf.getvalue()


def preview_png(file_name: str, data: bytes, width: int = 1400) -> bytes | None:
    """Render the first page of an uploaded certificate as a PNG for on-screen review."""
    from PIL import Image

    try:
        if data[:5] == b"%PDF-" or file_name.lower().endswith(".pdf"):
            import pypdfium2 as pdfium

            from .extract import PDFIUM_LOCK

            with PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data)
                try:
                    page = pdf[0]
                    img = page.render(scale=min(3.0, width / max(1, page.get_width()))).to_pil()
                finally:
                    pdf.close()
        else:
            Image.MAX_IMAGE_PIXELS = 60_000_000
            img = Image.open(io.BytesIO(data))
            img.load()
        img = img.convert("RGB")
        if img.width > width:
            img = img.resize((width, int(img.height * width / img.width)))
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:  # unreadable upload: the page shows a placeholder
        return None
