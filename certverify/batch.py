"""Turn teacher uploads into Submissions.

Two batch inputs are supported:

1. A responses sheet (.xlsx / .csv) exported from Google Forms, Microsoft Forms
   or any spreadsheet: one row per student, with a column holding the
   certificate link(s). Columns are detected automatically.
2. Certificate files: many PDFs / images, or a ZIP (e.g. the Google Drive
   folder where a Google Form stores uploaded files, downloaded as ZIP).
"""

from __future__ import annotations

import csv
import io
import os
import re
import zipfile
from dataclasses import dataclass, field

from .engine import split_links
from .extract import SUPPORTED_EXT
from .models import Submission
from .names import MATCH, compare_names, looks_like_person_name


class BatchError(Exception):
    """The upload cannot be processed; the message is shown to the teacher."""


@dataclass
class SheetInfo:
    rows: int = 0
    name_column: str = ""
    link_columns: list[str] = field(default_factory=list)
    email_column: str = ""
    roll_column: str = ""
    course_column: str = ""

    def describe(self) -> list[str]:
        out = [f"{self.rows} response rows read."]
        out.append(f"Student name column: '{self.name_column}'" if self.name_column
                   else "No student name column found: ownership cannot be checked.")
        out.append("Certificate link column(s): " + ", ".join(f"'{c}'" for c in self.link_columns))
        if self.roll_column:
            out.append(f"Roll / registration number column: '{self.roll_column}'")
        if self.email_column:
            out.append(f"Email column: '{self.email_column}'")
        if self.course_column:
            out.append(f"Course name column: '{self.course_column}'")
        return out


# ------------------------------------------------------------------ sheets

def _read_rows(filename: str, data: bytes) -> list[list[str]]:
    ext = os.path.splitext(filename.lower())[1]
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(data), data_only=True)
        except Exception as exc:  # openpyxl raises many types for corrupt files
            raise BatchError("The Excel file could not be opened.") from exc
        ws = wb.worksheets[0]
        rows = []
        for row in ws.iter_rows():
            values = []
            for cell in row:
                value = "" if cell.value is None else str(cell.value).strip()
                if cell.hyperlink is not None and cell.hyperlink.target and cell.hyperlink.target not in value:
                    value = f"{value} {cell.hyperlink.target}".strip()
                values.append(value)
            rows.append(values)
        return rows
    if ext in (".csv", ".tsv", ".txt"):
        for encoding in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), dialect)]
    if ext == ".xls":
        raise BatchError("Old .xls files are not supported. Open it in Excel and 'Save As' .xlsx or .csv.")
    raise BatchError("Upload the responses as an .xlsx or .csv file.")


_NAME_PREFERRED = ("student name", "full name", "name of the student", "name of student", "your name",
                   "candidate name", "participant name")
_NAME_EXCLUDE = ("course", "certificate", "platform", "file", "college", "institution", "school", "father",
                 "mother", "guardian", "parent", "company", "organisation", "organization", "instructor",
                 "university", "department", "branch", "user name", "username", "mentor", "faculty")
_ROLL = ("roll", "register", "registration", "reg no", "reg. no", "usn", "enrollment", "enrolment",
         "admission", "student id", "prn", "htno", "hall ticket")
_COURSE = ("course name", "name of the course", "course title", "course")


def _find_column(headers: list[str], preferred: tuple[str, ...], exclude: tuple[str, ...] = (),
                 fallback: tuple[str, ...] = ()) -> int | None:
    low = [h.lower() for h in headers]
    for key in preferred:
        for i, h in enumerate(low):
            if key in h and not any(x in h for x in exclude):
                return i
    for key in fallback:
        for i, h in enumerate(low):
            if key in h and not any(x in h for x in exclude):
                return i
    return None


_LINKISH = re.compile(r"(https?://|\bwww\.|\b[\w-]+\.[a-z]{2,}/\S+|\bUC-[0-9a-f]{8})", re.IGNORECASE)


def _cell_has_link(value: str) -> bool:
    return bool(_LINKISH.search(value or ""))


def parse_sheet(filename: str, data: bytes, max_rows: int = 2000) -> tuple[list[Submission], SheetInfo]:
    rows = _read_rows(filename, data)
    header_idx = next((i for i, r in enumerate(rows[:20]) if sum(1 for c in r if c) >= 2), None)
    if header_idx is None:
        raise BatchError("The sheet looks empty: no header row found.")
    headers = rows[header_idx]
    body = [(header_idx + 2 + i, r) for i, r in enumerate(rows[header_idx + 1:]) if any(c for c in r)]
    if not body:
        raise BatchError("The sheet has a header row but no responses.")
    if len(body) > max_rows:
        raise BatchError(f"The sheet has {len(body)} rows; the limit is {max_rows} per upload.")

    def col(i: int | None) -> str:
        return headers[i] if i is not None and i < len(headers) else ""

    email_i = _find_column(headers, ("email",))
    name_i = _find_column(headers, _NAME_PREFERRED, _NAME_EXCLUDE, fallback=("name",))
    roll_i = _find_column(headers, _ROLL, ("email",))
    course_i = _find_column(headers, _COURSE, ("link", "url", "certificate", "upload", "file"))

    link_cols = []
    for i in range(len(headers)):
        if i in (email_i, name_i, roll_i):
            continue
        values = [r[i] for _, r in body if i < len(r) and r[i]]
        if values and sum(1 for v in values if _cell_has_link(v)) >= max(1, len(values) // 3):
            link_cols.append(i)
    if not link_cols:
        raise BatchError("No column with certificate links was found. Make sure the form asked for the "
                         "certificate verification link (or a file upload).")
    if course_i in link_cols:
        course_i = None

    info = SheetInfo(rows=len(body), name_column=col(name_i), link_columns=[col(i) for i in link_cols],
                     email_column=col(email_i), roll_column=col(roll_i), course_column=col(course_i))

    def get(r: list[str], i: int | None) -> str:
        return r[i] if i is not None and i < len(r) else ""

    subs: list[Submission] = []
    for row_no, r in body:
        base = dict(student_name=get(r, name_i), student_email=get(r, email_i),
                    roll_number=get(r, roll_i), claimed_course=get(r, course_i))
        links = [u for i in link_cols for u in split_links(get(r, i))]
        if not links:
            subs.append(Submission(source=f"Row {row_no}", **base))
        for n, url in enumerate(links, 1):
            label = f"Row {row_no}" + (f" (link {n})" if len(links) > 1 else "")
            subs.append(Submission(source=label, link=url, **base))
    return subs, info


# ------------------------------------------------------------------ files

def name_from_filename(filename: str) -> str:
    """Google Forms saves uploads as '<original name> - <respondent name>.<ext>'."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    if " - " in stem:
        candidate = stem.rsplit(" - ", 1)[1].strip()
        if looks_like_person_name(candidate) and not re.search(r"certif|udemy|coursera|course", candidate, re.I):
            return candidate
    return ""


def _base(name: str) -> str:
    """File name without folders; ZIPs made on Windows may use backslashes."""
    return os.path.basename(name.replace("\\", "/"))


def collect_files(uploads: list[tuple[str, bytes]], max_files: int, max_unzipped_bytes: int,
                  max_file_bytes: int) -> tuple[list[Submission], list[str]]:
    subs: list[Submission] = []
    skipped: list[str] = []
    total_unzipped = 0

    def add(name: str, data: bytes) -> None:
        base = _base(name)
        ext = os.path.splitext(base.lower())[1]
        if ext not in SUPPORTED_EXT:
            skipped.append(f"{base}: not a PDF or image")
            return
        if len(data) > max_file_bytes:
            skipped.append(f"{base}: larger than {max_file_bytes // (1024 * 1024)} MB")
            return
        if len(subs) >= max_files:
            raise BatchError(f"Too many files: the limit is {max_files} per batch.")
        guessed = name_from_filename(base)
        subs.append(Submission(source=base, file_name=base, file_bytes=data, student_name=guessed,
                               name_from_filename=bool(guessed)))

    for filename, data in uploads:
        if filename.lower().endswith(".zip"):
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile as exc:
                raise BatchError(f"'{filename}' is not a valid ZIP file.") from exc
            with zf:
                for item in zf.infolist():
                    base = _base(item.filename)
                    if item.is_dir() or not base or base.startswith(".") or "__MACOSX" in item.filename:
                        continue
                    total_unzipped += item.file_size
                    if total_unzipped > max_unzipped_bytes:
                        raise BatchError("The ZIP is too large once extracted.")
                    if item.file_size > max_file_bytes:
                        skipped.append(f"{base}: larger than {max_file_bytes // (1024 * 1024)} MB")
                        continue
                    add(item.filename, zf.read(item))
        else:
            add(filename, data)
    if not subs:
        raise BatchError("No PDF or image certificates were found in the upload.")
    return subs, skipped


def _alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def attach_files_to_rows(rows: list[Submission], files: list[Submission]) -> tuple[list[Submission], int]:
    """Put each uploaded certificate file on its student's sheet row.

    Google Forms gives a responses sheet and, separately, a Drive folder of the
    uploaded files named '<file> - <respondent>'. A file is attached to a row when
    exactly one row matches it by roll number / USN found in the file name, or else
    by the respondent name in the file name. Anything ambiguous stays a separate
    item, so nothing is ever attached to the wrong student.
    Returns (all submissions, number of files attached).
    """
    attached = 0
    leftover: list[Submission] = []
    for f in files:
        stem = _alnum(os.path.splitext(_base(f.file_name))[0])
        by_roll = [r for r in rows if r.file_bytes is None and len(_alnum(r.roll_number)) >= 5
                   and _alnum(r.roll_number) in stem]
        matches = by_roll or ([r for r in rows if r.file_bytes is None and r.student_name and f.student_name
                               and compare_names(r.student_name, f.student_name) == MATCH]
                              if f.name_from_filename else [])
        if len(matches) == 1:
            row = matches[0]
            row.file_bytes, row.file_name = f.file_bytes, f.file_name
            row.source = f"{row.source} + file {_base(f.file_name)}"[:300]
            attached += 1
        else:
            leftover.append(f)
    return rows + leftover, attached


TEMPLATE_HEADERS = ["Student Name", "Roll Number", "Email", "Course Name", "Certificate Verification Link"]
