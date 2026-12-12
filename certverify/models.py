"""Data structures shared across the verification pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# Verdicts
GENUINE = "GENUINE"
FAKE = "FAKE"
REVIEW = "REVIEW"

STATUS_LABELS = {GENUINE: "Genuine", FAKE: "Fake", REVIEW: "Needs review"}

# Finding levels
FAIL = "fail"  # hard evidence of forgery -> FAKE
WARN = "review"  # something a human should look at -> REVIEW
PASS = "pass"  # positive evidence  # noqa: S105 (not a password)
INFO = "info"  # neutral context


@dataclass
class Finding:
    level: str
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class Submission:
    """One certificate to check: a link, a file, or both."""

    source: str  # human readable origin, e.g. "Row 4" or "file.pdf"
    student_name: str = ""
    student_email: str = ""
    roll_number: str = ""
    claimed_course: str = ""
    link: str = ""
    file_name: str = ""
    file_bytes: bytes | None = None
    name_from_filename: bool = False  # student_name guessed from a file name


@dataclass
class Record:
    """Certificate details, either read from the file or from the issuer."""

    name: str = ""
    course: str = ""
    date: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class Result:
    index: int
    source: str
    student_name: str = ""
    student_email: str = ""
    roll_number: str = ""
    file_name: str = ""
    input_link: str = ""
    platform: str = ""
    certificate_id: str = ""
    verification_url: str = ""
    on_certificate: Record = field(default_factory=Record)
    official: Record | None = None
    findings: list[Finding] = field(default_factory=list)
    status: str = REVIEW
    summary: str = ""
    platform_key: str = ""
    # Fingerprints and raw technical evidence, shown under "Advanced details".
    technical: dict[str, Any] = field(default_factory=dict)
    # Duplicate groups this certificate belongs to (filled in per batch).
    duplicates: list[dict[str, Any]] = field(default_factory=list)

    def add(self, level: str, code: str, message: str) -> None:
        if not any(f.code == code and f.message == message for f in self.findings):
            self.findings.append(Finding(level, code, message))

    def has(self, level: str) -> bool:
        return any(f.level == level for f in self.findings)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status_label"] = STATUS_LABELS.get(self.status, self.status)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Result:
        data = dict(data)
        data.pop("status_label", None)
        data["on_certificate"] = Record(**(data.get("on_certificate") or {}))
        official = data.get("official")
        data["official"] = Record(**official) if official else None
        data["findings"] = [Finding(**f) for f in data.get("findings") or []]
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})
