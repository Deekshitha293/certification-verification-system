"""Database layer (SQLAlchemy Core).

SQLite is the default (a single file in DATA_DIR, no server, ₹0). All queries
use portable SQLAlchemy Core constructs, so switching to PostgreSQL later is a
matter of setting DATABASE_URL=postgresql+psycopg://... and installing the
driver. Times are stored as ISO-8601 UTC strings; JSON as text.
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    create_engine,
    delete,
    event,
    func,
    insert,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine

SCHEMA_VERSION = 3

# job states
QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
# item states
PENDING, CHECKED = "pending", "checked"
# batch phases (what the teacher sees, on top of the worker's job status)
DRAFT, ACTIVE, FINALIZED = "draft", "active", "finalized"

metadata = MetaData()

meta = Table("meta", metadata,
             Column("key", String(64), primary_key=True),
             Column("value", Text, nullable=False))

# Results are stored as JSON; an item is a duplicate when its "duplicates" list is
# not empty. (A plain LIKE on "DUPLICATE" also matched the empty list: LIKE is
# case-insensitive in SQLite.)
HAS_DUPLICATES = '%"duplicates": [{%'

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("email", String(254), nullable=False, unique=True),
    Column("name", String(200), nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("role", String(20), nullable=False, default="staff"),  # admin | staff
    Column("is_active", Boolean, nullable=False, default=True),
    Column("session_version", Integer, nullable=False, default=1),
    Column("failed_logins", Integer, nullable=False, default=0),
    Column("locked_until", String(32)),
    Column("created_at", String(32), nullable=False),
    Column("last_login_at", String(32)),
)

jobs = Table(
    "jobs", metadata,
    Column("id", String(32), primary_key=True),
    Column("created_at", String(32), nullable=False),
    Column("created_by", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("kind", String(20), nullable=False),
    Column("title", String(300), nullable=False),
    Column("status", String(20), nullable=False),
    Column("total", Integer, nullable=False, default=0),
    Column("notes", Text, nullable=False, default="[]"),
    Column("error", Text, nullable=False, default=""),
    Column("lease_owner", String(64)),
    Column("lease_until", String(32)),
    Column("finished_at", String(32)),
    # added in schema 3
    Column("phase", String(20), nullable=False, default=ACTIVE, server_default=ACTIVE),
    Column("class_section", String(200), nullable=False, default="", server_default=""),
    Column("is_demo", Boolean, nullable=False, default=False, server_default="0"),
    Column("finalized_at", String(32)),
    Column("finalized_by", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("files_deleted_at", String(32)),
)
Index("jobs_created", jobs.c.created_at)
Index("jobs_status", jobs.c.status)

items = Table(
    "items", metadata,
    Column("job_id", String(32), ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True),
    Column("idx", Integer, primary_key=True),
    Column("state", String(20), nullable=False, default=PENDING),
    Column("source", String(300), nullable=False),
    Column("student_name", String(200), nullable=False, default=""),
    Column("student_email", String(254), nullable=False, default=""),
    Column("roll_number", String(100), nullable=False, default=""),
    Column("claimed_course", String(300), nullable=False, default=""),
    Column("link", Text, nullable=False, default=""),
    Column("file_name", String(300), nullable=False, default=""),
    Column("file_key", String(200)),
    Column("official_image_key", String(200)),
    Column("name_from_filename", Boolean, nullable=False, default=False),
    Column("auto_status", String(20)),
    Column("base_result", Text),  # result before batch-level checks
    Column("result", Text),  # final automatic result (JSON)
    Column("review_status", String(20)),  # teacher's decision: GENUINE | FAKE
    Column("review_note", Text, nullable=False, default=""),
    Column("reviewed_by", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("reviewed_at", String(32)),
    Column("checked_at", String(32)),
    # added in schema 3
    Column("file_sha256", String(64)),
    Column("image_hash", String(64)),
)

registry = Table(
    "registry", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", String(100), nullable=False),
    Column("cert_id", String(100), nullable=False),
    Column("student_name", String(200), nullable=False),
    Column("job_id", String(32), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
    Column("source", String(300), nullable=False),
    Column("created_at", String(32), nullable=False),
    # added in schema 3
    Column("idx", Integer),
    Column("file_sha256", String(64)),
    Column("image_hash", String(64)),
)
Index("registry_cert", registry.c.platform, registry.c.cert_id)
Index("registry_sha", registry.c.file_sha256)

settings = Table("settings", metadata,
                 Column("key", String(64), primary_key=True),
                 Column("value", Text, nullable=False))

audit_log = Table(
    "audit_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("at", String(32), nullable=False),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("user_email", String(254), nullable=False, default=""),
    Column("action", String(50), nullable=False),
    Column("detail", Text, nullable=False, default=""),
    Column("ip", String(64), nullable=False, default=""),
)
Index("audit_at", audit_log.c.at)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _later(seconds: int) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _sqlite_pragmas(dbapi_conn: Any, _: Any) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            from pathlib import Path

            Path(path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
        event.listen(engine, "connect", _sqlite_pragmas)
        return engine
    return create_engine(url, pool_pre_ping=True)


class Database:
    def __init__(self, url: str) -> None:
        self.engine = make_engine(url)
        self.url = url
        self.prepare()

    def prepare(self) -> None:
        """Create missing tables and add columns introduced by newer versions."""
        metadata.create_all(self.engine)
        inspector = inspect(self.engine)
        with self.engine.begin() as c:
            for table in (jobs, items, registry):
                present = {col["name"] for col in inspector.get_columns(table.name)}
                for col in table.columns:
                    if col.name not in present:
                        ddl = f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(self.engine.dialect)}"
                        if col.server_default is not None:
                            ddl += f" NOT NULL DEFAULT '{col.server_default.arg}'"
                        c.execute(text(ddl))
            row = c.execute(select(meta.c.value).where(meta.c.key == "schema_version")).first()
            if row is None:
                c.execute(insert(meta).values(key="schema_version", value=str(SCHEMA_VERSION)))
            elif int(row.value) < SCHEMA_VERSION:
                c.execute(update(meta).where(meta.c.key == "schema_version").values(value=str(SCHEMA_VERSION)))

    def schema_version(self) -> int:
        with self.engine.connect() as c:
            return int(c.execute(select(meta.c.value).where(meta.c.key == "schema_version")).scalar_one())

    # ------------------------------------------------------------ settings
    def get_settings(self) -> dict[str, str]:
        with self.engine.connect() as c:
            return {r.key: r.value for r in c.execute(select(settings))}

    def set_settings(self, values: dict[str, str]) -> None:
        with self.engine.begin() as c:
            for key, value in values.items():
                c.execute(delete(settings).where(settings.c.key == key))
                c.execute(insert(settings).values(key=key, value=str(value)))

    # ------------------------------------------------------------ users
    def count_users(self) -> int:
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(users)).scalar_one()

    def create_user(self, email: str, name: str, password_hash: str, role: str = "staff") -> int:
        with self.engine.begin() as c:
            res = c.execute(insert(users).values(email=email.lower().strip(), name=name.strip(),
                                                 password_hash=password_hash, role=role, is_active=True,
                                                 session_version=1, failed_logins=0, created_at=now()))
            return int(res.inserted_primary_key[0])

    def get_user(self, user_id: int) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(select(users).where(users.c.id == user_id)).mappings().first()
        return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(select(users).where(users.c.email == email.lower().strip())).mappings().first()
        return dict(row) if row else None

    def list_users(self) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(users).order_by(users.c.name)).mappings()]

    def update_user(self, user_id: int, **values: Any) -> None:
        with self.engine.begin() as c:
            c.execute(update(users).where(users.c.id == user_id).values(**values))

    def count_active_admins(self) -> int:
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(users).where(
                and_(users.c.role == "admin", users.c.is_active.is_(True)))).scalar_one()

    # ------------------------------------------------------------ jobs
    def create_job(self, job_id: str, user_id: int | None, kind: str, title: str, notes: list[str],
                   rows: list[dict], *, draft: bool = False, class_section: str = "", is_demo: bool = False) -> None:
        with self.engine.begin() as c:
            c.execute(insert(jobs).values(id=job_id, created_at=now(), created_by=user_id, kind=kind,
                                          title=title[:300], status=DRAFT if draft else QUEUED, total=len(rows),
                                          notes=json.dumps(notes), error="", phase=DRAFT if draft else ACTIVE,
                                          class_section=class_section[:200], is_demo=is_demo))
            if rows:
                c.execute(insert(items), [{"job_id": job_id, "idx": i, "state": PENDING, **row}
                                          for i, row in enumerate(rows)])

    def append_items(self, job_id: str, rows: list[dict], notes: list[str]) -> None:
        """Add items to a draft batch (indices continue after the existing ones)."""
        with self.engine.begin() as c:
            job = c.execute(select(jobs.c.total, jobs.c.notes).where(jobs.c.id == job_id)).first()
            start = job.total
            if rows:
                c.execute(insert(items), [{"job_id": job_id, "idx": start + i, "state": PENDING, **row}
                                          for i, row in enumerate(rows)])
            c.execute(update(jobs).where(jobs.c.id == job_id).values(
                total=start + len(rows), notes=json.dumps(json.loads(job.notes) + notes)))

    def next_index(self, job_id: str) -> int:
        with self.engine.connect() as c:
            return c.execute(select(jobs.c.total).where(jobs.c.id == job_id)).scalar_one()

    def update_job(self, job_id: str, **values: Any) -> None:
        with self.engine.begin() as c:
            c.execute(update(jobs).where(jobs.c.id == job_id).values(**values))

    def _counts(self, c: Any, job_id: str) -> dict[str, int]:
        final = func.coalesce(items.c.review_status, items.c.auto_status)
        rows = c.execute(select(final.label("s"), func.count().label("n"))
                         .where(and_(items.c.job_id == job_id, items.c.state == CHECKED))
                         .group_by(final)).all()
        counts = {r.s: r.n for r in rows}
        counts["checked"] = sum(counts.values())
        counts["duplicates"] = c.execute(select(func.count()).select_from(items).where(and_(
            items.c.job_id == job_id, items.c.result.like(HAS_DUPLICATES)))).scalar_one()
        counts["reviewed"] = c.execute(select(func.count()).select_from(items).where(
            and_(items.c.job_id == job_id, items.c.review_status.is_not(None)))).scalar_one()
        return counts

    def get_job(self, job_id: str) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(select(jobs, users.c.name.label("owner_name"))
                            .select_from(jobs.outerjoin(users, users.c.id == jobs.c.created_by))
                            .where(jobs.c.id == job_id)).mappings().first()
            if not row:
                return None
            job = dict(row)
            job["notes"] = json.loads(job["notes"])
            job["counts"] = self._counts(c, job_id)
            job["done"] = job["counts"]["checked"]
        job["display_status"] = display_status(job)
        return job

    def list_jobs(self, user_id: int | None, limit: int = 100, demo: bool | None = None) -> list[dict]:
        q = select(jobs.c.id).order_by(jobs.c.created_at.desc()).limit(limit)
        if user_id is not None:
            q = q.where(jobs.c.created_by == user_id)
        if demo is not None:
            q = q.where(jobs.c.is_demo.is_(demo))
        with self.engine.connect() as c:
            ids = [r.id for r in c.execute(q)]
        return [j for j in (self.get_job(i) for i in ids) if j]

    def claim_job(self, worker_id: str, lease_seconds: int = 120) -> str | None:
        """Atomically take the oldest queued job (or one whose worker died)."""
        with self.engine.begin() as c:
            candidates = c.execute(
                select(jobs.c.id).where(or_(jobs.c.status == QUEUED,
                                            and_(jobs.c.status == RUNNING, jobs.c.lease_until < now())))
                .order_by(jobs.c.created_at).limit(5)).all()
            for row in candidates:
                res = c.execute(update(jobs).where(and_(
                    jobs.c.id == row.id,
                    or_(jobs.c.status == QUEUED, and_(jobs.c.status == RUNNING, jobs.c.lease_until < now())),
                )).values(status=RUNNING, lease_owner=worker_id, lease_until=_later(lease_seconds)))
                if res.rowcount == 1:
                    return row.id
        return None

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: int = 120) -> None:
        with self.engine.begin() as c:
            c.execute(update(jobs).where(and_(jobs.c.id == job_id, jobs.c.lease_owner == worker_id))
                      .values(lease_until=_later(lease_seconds)))

    def finish_job(self, job_id: str, status: str = DONE, error: str = "") -> None:
        with self.engine.begin() as c:
            c.execute(update(jobs).where(jobs.c.id == job_id).values(
                status=status, error=error, lease_owner=None, lease_until=None, finished_at=now()))

    def requeue_job(self, job_id: str) -> None:
        with self.engine.begin() as c:
            c.execute(update(jobs).where(and_(jobs.c.id == job_id, jobs.c.status.not_in((RUNNING, DRAFT))))
                      .values(status=QUEUED, error=""))

    def running_jobs(self) -> int:
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(jobs).where(
                jobs.c.status.in_((QUEUED, RUNNING)))).scalar_one()

    def delete_job(self, job_id: str) -> None:
        with self.engine.begin() as c:
            c.execute(delete(registry).where(registry.c.job_id == job_id))
            c.execute(delete(items).where(items.c.job_id == job_id))
            c.execute(delete(jobs).where(jobs.c.id == job_id))

    def jobs_with_files(self) -> list[dict]:
        """Batches whose uploaded files are still stored (for the retention policy)."""
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(jobs.c.id, jobs.c.created_at, jobs.c.phase, jobs.c.status,
                                                      jobs.c.finalized_at).where(jobs.c.files_deleted_at.is_(None)))
                    .mappings()]

    def demo_job_ids(self) -> list[str]:
        with self.engine.connect() as c:
            return [r.id for r in c.execute(select(jobs.c.id).where(jobs.c.is_demo.is_(True)))]

    def attention_items(self, user_id: int | None, limit: int = 15) -> list[dict]:
        """Checked items whose final result is Fake or Needs review (newest first)."""
        final = func.coalesce(items.c.review_status, items.c.auto_status)
        q = (select(items.c.job_id, items.c.idx, items.c.student_name, items.c.source, items.c.roll_number,
                    final.label("final"), items.c.review_status, jobs.c.title, jobs.c.is_demo, items.c.result)
             .select_from(items.join(jobs, jobs.c.id == items.c.job_id))
             .where(and_(items.c.state == CHECKED, final.in_(("FAKE", "REVIEW"))))
             .order_by(jobs.c.created_at.desc(), items.c.idx).limit(limit))
        if user_id is not None:
            q = q.where(jobs.c.created_by == user_id)
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def pending_reviews(self, user_id: int | None, limit: int = 500) -> list[dict]:
        """Items still waiting for a teacher: automatic 'Needs review' without a final decision."""
        q = (select(items.c.job_id, items.c.idx, items.c.student_name, items.c.source, items.c.roll_number,
                    items.c.result, items.c.review_status, jobs.c.title, jobs.c.is_demo, jobs.c.phase)
             .select_from(items.join(jobs, jobs.c.id == items.c.job_id))
             .where(and_(items.c.state == CHECKED, items.c.auto_status == "REVIEW",
                         or_(items.c.review_status.is_(None), items.c.review_status == "REVIEW")))
             .order_by(jobs.c.created_at, items.c.idx).limit(limit))
        if user_id is not None:
            q = q.where(jobs.c.created_by == user_id)
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def dashboard_counts(self, user_id: int | None) -> dict[str, int]:
        final = func.coalesce(items.c.review_status, items.c.auto_status)
        base = items.join(jobs, jobs.c.id == items.c.job_id)
        cond = [items.c.state == CHECKED]
        if user_id is not None:
            cond.append(jobs.c.created_by == user_id)
        with self.engine.connect() as c:
            rows = c.execute(select(final.label("s"), func.count().label("n")).select_from(base)
                             .where(and_(*cond)).group_by(final)).all()
            counts = {r.s: r.n for r in rows}
            sub_cond = [] if user_id is None else [jobs.c.created_by == user_id]
            counts["submitted"] = c.execute(select(func.count()).select_from(base).where(
                and_(jobs.c.phase != DRAFT, *sub_cond))).scalar_one()
            counts["pending"] = c.execute(select(func.count()).select_from(base).where(and_(
                *cond, items.c.auto_status == "REVIEW",
                or_(items.c.review_status.is_(None), items.c.review_status == "REVIEW")))).scalar_one()
            counts["duplicates"] = c.execute(select(func.count()).select_from(base).where(and_(
                *cond, items.c.result.like(HAS_DUPLICATES)))).scalar_one()
        return counts

    def duplicate_items(self, user_id: int | None, job_id: str | None = None) -> list[dict]:
        q = (select(items.c.job_id, items.c.idx, items.c.student_name, items.c.source, items.c.result,
                    items.c.checked_at, jobs.c.title, jobs.c.created_at)
             .select_from(items.join(jobs, jobs.c.id == items.c.job_id))
             .where(and_(items.c.state == CHECKED, items.c.result.like(HAS_DUPLICATES)))
             .order_by(jobs.c.created_at, items.c.idx))
        if user_id is not None:
            q = q.where(jobs.c.created_by == user_id)
        if job_id is not None:
            q = q.where(items.c.job_id == job_id)
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    # ------------------------------------------------------------ items
    def pending_items(self, job_id: str) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(items).where(
                and_(items.c.job_id == job_id, items.c.state == PENDING)).order_by(items.c.idx)).mappings()]

    def all_items(self, job_id: str) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(
                select(items).where(items.c.job_id == job_id).order_by(items.c.idx)).mappings()]

    def get_item(self, job_id: str, idx: int) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(select(items).where(and_(items.c.job_id == job_id, items.c.idx == idx))).mappings().first()
        return dict(row) if row else None

    def update_item(self, job_id: str, idx: int, **values: Any) -> None:
        with self.engine.begin() as c:
            c.execute(update(items).where(and_(items.c.job_id == job_id, items.c.idx == idx)).values(**values))

    # ------------------------------------------------------------ registry
    def register(self, job_id: str, entries: list[dict]) -> None:
        with self.engine.begin() as c:
            c.execute(delete(registry).where(registry.c.job_id == job_id))
            if entries:
                c.execute(insert(registry), [{**e, "job_id": job_id, "created_at": now()} for e in entries])

    def history(self, platform: str, cert_id: str, exclude_job: str) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(select(registry).where(and_(
                registry.c.platform == platform, registry.c.cert_id == cert_id, registry.c.job_id != exclude_job,
            )).order_by(registry.c.created_at)).mappings()
            return [dict(r) for r in rows]

    def fingerprints(self, exclude_job: str) -> list[dict]:
        """Earlier submissions' file fingerprints (for duplicates across batches)."""
        with self.engine.connect() as c:
            rows = c.execute(select(registry.c.job_id, registry.c.idx, registry.c.student_name, registry.c.source,
                                    registry.c.created_at, registry.c.file_sha256, registry.c.image_hash,
                                    registry.c.platform, registry.c.cert_id, jobs.c.title)
                             .select_from(registry.join(jobs, jobs.c.id == registry.c.job_id))
                             .where(and_(registry.c.job_id != exclude_job,
                                         or_(registry.c.file_sha256.is_not(None), registry.c.image_hash.is_not(None))))
                             .order_by(registry.c.created_at)).mappings()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ audit
    def audit(self, user: dict | None, action: str, detail: str = "", ip: str = "") -> None:
        with self.engine.begin() as c:
            c.execute(insert(audit_log).values(at=now(), user_id=user["id"] if user else None,
                                               user_email=user["email"] if user else "", action=action,
                                               detail=detail[:1000], ip=ip[:64]))

    def list_audit(self, limit: int = 300) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(
                select(audit_log).order_by(audit_log.c.id.desc()).limit(limit)).mappings()]


def display_status(job: dict) -> str:
    """Draft / Processing / Needs Review / Completed, as shown to teachers."""
    if job.get("phase") == DRAFT:
        return "Draft"
    if job.get("phase") == FINALIZED:
        return "Completed"
    if job["status"] in (QUEUED, RUNNING) or job["done"] < job["total"]:
        return "Failed" if job["status"] == FAILED else "Processing"
    return "Needs Review"


def new_job_id() -> str:
    return secrets.token_hex(16)
