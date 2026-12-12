import io
import zipfile

import pytest
from openpyxl import Workbook

from certverify.batch import BatchError, collect_files, name_from_filename, parse_sheet

GOOGLE_CSV = (
    "Timestamp,Email Address,Full Name,Roll Number,Course Name,Certificate Link\n"
    "2024/01/01 10:00,a@x.edu,Priya Sharma,21CS001,Python,https://ude.my/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485\n"
    "2024/01/01 10:05,b@x.edu,Rahul Verma,21CS002,Java,\"https://coursera.org/verify/ABCD1234EFGH, "
    "https://udemy-verify.in/x\"\n"
    "2024/01/01 10:07,c@x.edu,Kiran Rao,21CS003,ML,\n"
)


def test_google_forms_csv():
    subs, info = parse_sheet("responses.csv", GOOGLE_CSV.encode())
    assert info.name_column == "Full Name"
    assert info.link_columns == ["Certificate Link"]
    assert info.roll_column == "Roll Number"
    assert info.course_column == "Course Name"
    assert [s.source for s in subs] == ["Row 2", "Row 3 (link 1)", "Row 3 (link 2)", "Row 4"]
    assert subs[0].student_name == "Priya Sharma" and subs[0].roll_number == "21CS001"
    assert subs[3].link == ""  # missing submission is still reported


def test_microsoft_forms_xlsx_with_hyperlinks():
    wb = Workbook()
    ws = wb.active
    ws.append(["ID", "Start time", "Completion time", "Email", "Name", "Student Name", "Upload certificate URL"])
    ws.append([1, "x", "y", "anonymous", "", "Priya Sharma", "Certificate"])
    ws["G2"].hyperlink = "https://ude.my/UC-9fe0a1b2-f6ea-4881-b11f-91097be76485"
    buf = io.BytesIO()
    wb.save(buf)
    subs, info = parse_sheet("ms.xlsx", buf.getvalue())
    assert info.name_column == "Student Name"
    assert subs[0].link.startswith("https://ude.my/UC-9fe0a1b2")


def test_sheet_errors():
    with pytest.raises(BatchError):
        parse_sheet("x.xls", b"")
    with pytest.raises(BatchError):
        parse_sheet("x.csv", b"Name,Age\nA,1\n")


def test_name_from_google_forms_filename():
    assert name_from_filename("Udemy cert - Priya Sharma.pdf") == "Priya Sharma"
    assert name_from_filename("certificate.pdf") == ""
    assert name_from_filename("Priya - Udemy Certificate.pdf") == ""


def test_zip_collection():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Upload (File responses)/cert - Priya Sharma.pdf", b"%PDF-1.4")
        zf.writestr("__MACOSX/._junk.pdf", b"x")
        zf.writestr("notes.txt", b"x")
    subs, skipped = collect_files([("folder.zip", buf.getvalue())], 10, 10_000_000, 1_000_000)
    assert len(subs) == 1 and subs[0].student_name == "Priya Sharma" and subs[0].name_from_filename
    assert any("notes.txt" in s for s in skipped)


def test_zip_bomb_guard():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.pdf", b"0" * 5_000_000)
    with pytest.raises(BatchError):
        collect_files([("x.zip", buf.getvalue())], 10, 1_000_000, 10_000_000)
