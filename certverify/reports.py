"""Downloadable reports: one Excel sheet, one class summary PDF, and a per-student PDF."""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape

from .models import FAKE, GENUINE, REVIEW, STATUS_LABELS


def _course(r: dict[str, Any]) -> str:
    return (r.get("official") or {}).get("course", "") or (r.get("on_certificate") or {}).get("course", "")


def _decided_by(r: dict[str, Any]) -> str:
    if r.get("review_status"):
        return f"Teacher ({r['reviewed_by']})" if r.get("reviewed_by") else "Teacher"
    return "Automatic"


def _reason(r: dict[str, Any]) -> str:
    return r.get("review_note") or r.get("summary") or ""


def _shorten(text: str, limit: int = 240) -> str:
    """Cut long text at a word boundary for the PDF table (the Excel sheet keeps it whole)."""
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:(") + "…"


# What the teacher needs per student, in reading order. Technical detail stays in the app
# (and in the per-student PDF), not in the class spreadsheet.
COLUMNS = [
    ("#", None),
    ("USN / Roll no.", lambda r: r["roll_number"]),
    ("Student name", lambda r: r["student_name"] or r["source"]),
    ("Email", lambda r: r["student_email"]),
    ("Platform", lambda r: r["platform"]),
    ("Course", _course),
    ("Certificate ID", lambda r: r["certificate_id"]),
    ("Status", lambda r: STATUS_LABELS.get(r["status"], r["status"] or "")),
    ("Reason", _reason),
    ("Decided by", _decided_by),
    ("Verification link", lambda r: r["verification_url"] or r["input_link"]),
]

COLORS = {GENUINE: "C6EFCE", FAKE: "FFC7CE", REVIEW: "FFEB9C"}
TEXT_COLORS = {GENUINE: "006100", FAKE: "9C0006", REVIEW: "7F6000"}
STATUS_MEANING = {
    GENUINE: "Confirmed against the issuer's official record.",
    FAKE: "Clear evidence of forgery (e.g. the official record does not exist or belongs to someone else).",
    REVIEW: "Could not be confirmed automatically; the teacher must check before deciding.",
}


def sorted_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same order in the Excel sheet and the PDF: by USN, then name."""
    return sorted(results, key=lambda r: ((r.get("roll_number") or "~").lower(), (r["student_name"] or "").lower()))


def _rows(results: list[dict[str, Any]]) -> list[list[Any]]:
    return [[i] + [fn(r) for _, fn in COLUMNS[1:]] for i, r in enumerate(sorted_results(results), 1)]


def _counts(results: list[dict[str, Any]]) -> dict[str, int]:
    counts = {GENUINE: 0, FAKE: 0, REVIEW: 0}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return counts


def report_state(job: dict[str, Any]) -> str:
    if job.get("phase") == "finalized":
        return f"FINAL (finalized {(job.get('finalized_at') or '')[:10]})"
    return "PROVISIONAL: batch not finalized yet, decisions may still change"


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
    """One workbook: 'Students' (one row per student) and 'Summary' (totals)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Students"
    names = [c for c, _ in COLUMNS]
    ws.append(names)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243143")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    status_col = names.index("Status") + 1
    link_col = names.index("Verification link") + 1
    for r, row in zip(sorted_results(results), _rows(results), strict=True):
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
    widths = [5, 16, 24, 28, 12, 32, 22, 14, 60, 20, 42]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = ws.dimensions

    summary = wb.create_sheet("Summary")
    counts = _counts(results)
    summary.append(["Certificate verification summary"])
    summary["A1"].font = Font(bold=True, size=14)
    for line in institution_lines(site, job):
        summary.append([line])
    if job.get("is_demo"):
        summary.append(["DEMO DATA - synthetic examples, not real students"])
    summary.append([])
    summary.append(["Batch", job.get("title", "")])
    summary.append(["Checked on (UTC)", (job.get("created_at") or "")[:16].replace("T", " ")])
    summary.append(["Report status", report_state(job)])
    summary.append([])
    summary.append(["Total students", len(results)])
    for status in (GENUINE, FAKE, REVIEW):
        summary.append([STATUS_LABELS[status], counts.get(status, 0), STATUS_MEANING[status]])
        summary.cell(summary.max_row, 1).fill = PatternFill("solid", fgColor=COLORS[status])
    summary.append(["Decided by a teacher", sum(1 for r in results if r.get("review_status"))])
    for row in summary.iter_rows(min_row=2):
        if row[0].value in ("Batch", "Checked on (UTC)", "Report status", "Total students"):
            row[0].font = Font(bold=True)
    summary.column_dimensions["A"].width = 24
    summary.column_dimensions["B"].width = 44
    summary.column_dimensions["C"].width = 80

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
    """The one summary PDF: totals, one row per student and a sign-off line."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = _pdf_styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title="Certificate verification summary")
    counts = _counts(results)
    rows = sorted_results(results)

    totals = Table([["Total", "Genuine", "Fake", "Needs review"],
                    [len(results), counts[GENUINE], counts[FAKE], counts[REVIEW]]],
                   colWidths=[45.5 * mm] * 4)
    totals.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, 0), 8.5),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 1), (-1, 1), 15), ("TOPPADDING", (0, 1), (-1, 1), 4), ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8ECF2")),
        ("BACKGROUND", (1, 1), (1, 1), _status_color(GENUINE)),
        ("BACKGROUND", (2, 1), (2, 1), _status_color(FAKE)),
        ("BACKGROUND", (3, 1), (3, 1), _status_color(REVIEW)),
    ]))

    data = [["#", "USN / Roll no.", "Student", "Platform / course", "Result", "Reason"]]
    for i, r in enumerate(rows, 1):
        result = STATUS_LABELS.get(r["status"], r["status"] or "") + (" (teacher)" if r.get("review_status") else "")
        data.append([i, _p(r.get("roll_number", ""), st["small"]), _p(r["student_name"] or r["source"], st["small"]),
                     _p(f"{r['platform']}\n{_course(r)}".strip(), st["small"]), _p(result, st["small"]),
                     _p(_shorten(_reason(r)), st["small"])])
    table = Table(data, colWidths=[8 * mm, 26 * mm, 36 * mm, 40 * mm, 22 * mm, 50 * mm], repeatRows=1)
    style = [("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
             ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
             ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#243143")),
             ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    for i, r in enumerate(rows, 1):
        style.append(("BACKGROUND", (4, i), (4, i), _status_color(r["status"])))
    table.setStyle(TableStyle(style))

    legend = " ".join(f"<b>{STATUS_LABELS[s]}:</b> {escape(STATUS_MEANING[s])}" for s in (GENUINE, FAKE, REVIEW))
    story: list[Any] = [
        *_header(st, "Certificate verification summary", job, site, logo, 182),
        _p(f"Batch: {job.get('title', '')} · checked {(job.get('created_at') or '')[:16].replace('T', ' ')} UTC",
           st["body"]),
        _p(f"Report status: {report_state(job)}", st["body"]),
        Spacer(1, 6), totals, Spacer(1, 8), table, Spacer(1, 8),
        Paragraph(legend + " \"(teacher)\" means a teacher made the final decision.", st["muted"]),
        Spacer(1, 22),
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
