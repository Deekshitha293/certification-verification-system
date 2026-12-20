"""SQLite -> PostgreSQL migration (and back). Synthetic data only.

With TEST_DATABASE_URL set, the target is a real PostgreSQL database; otherwise a second
SQLite file, so the logic is tested in every run."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from certverify import transfer as T
from certverify.db import Database
from certverify.jobs import JobService, drain
from certverify.migrate import MigrationError, migrate
from certverify.models import Submission
from certverify.storage import LocalStorage
from tests.conftest import OWNER_ID, udemy_certificate


def _sha(path) -> str:  # noqa: ANN001
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def sqlite_source(tmp_path, official_fetcher):
    """A realistic SQLite database: accounts, two checked batches (one with a file), a
    duplicate across batches, teacher decisions, settings and activity."""
    url = f"sqlite:///{tmp_path / 'data' / 'certverify.db'}"
    db = Database(url)
    admin = db.create_user("hod@college.edu", "Dr. Lakshmi Prasad", "hash-a", role="admin")
    staff = db.create_user("teacher@college.edu", "Ravi Kumar", "hash-b")
    db.set_settings({"institution_name": "B.N.M. Institute of Technology", "retention": "90"})
    service = JobService(db, LocalStorage(str(tmp_path / "data" / "uploads")), official_fetcher, worker_threads=2)
    subs = [Submission("Row 2", student_name="Priya Sharma", roll_number="1BG22AI001",
                       link=f"https://ude.my/{OWNER_ID}"),
            Submission("Row 3", student_name="Zoë Fernandes Śrī", file_name="c.jpg",
                       file_bytes=udemy_certificate()),
            Submission("Row 4", student_name="Arjun", link="https://udemy-certificate-verify.in/x")]
    first = service.submit(admin, "sheet", "VII Sem AIML", subs, ["note ✓"], class_section="AIML-A")
    second = service.submit(staff, "single", "Re-submission", [subs[0]], [])
    drain(service)
    db.update_item(first, 2, review_status="FAKE", review_note="Fake site, confirmed by HOD", reviewed_by=admin,
                   reviewed_at="2026-12-01T10:00:00+00:00")
    db.finalize_job(first, admin, allow_pending=True)
    for i in range(30):
        db.audit({"id": staff, "email": "teacher@college.edu"}, "page_view", f"#{i}", "10.0.0.5")
    db.engine.dispose()
    return {"url": url, "path": tmp_path / "data" / "certverify.db", "data_dir": tmp_path / "data",
            "jobs": (first, second)}


def test_full_migration_is_exact_and_leaves_the_original_untouched(sqlite_source, databases):
    target = databases.new("target")
    source_summary = T.summary(T.read_dataset(create_engine(sqlite_source["url"])))
    original = _sha(sqlite_source["path"])
    report = migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)

    assert report["status"] == "ok"
    assert all(t["match"] for t in report["tables"].values())
    assert report["tables"]["audit_log"]["target_rows"] >= 30
    assert report["tables"]["items"]["target_rows"] == 4
    assert sum(report["relationships"].values()) == 0 and report["sequences_ok"]
    # backup of the original was made and verified; the original did not change
    backup = Path(report["source_backup"]["file"])
    assert _sha(backup) == report["source_backup"]["sha256"]
    assert not list(backup.parent.glob("*.sqlite3-*")), "the backup copy must be one self-contained file"
    assert _sha(sqlite_source["path"]) == original
    assert list((sqlite_source["data_dir"] / "backups").glob("migration-report-*.txt"))

    # the copy is identical, row for row
    tdb = Database(target)
    assert T.summary(T.read_dataset(tdb.engine)) == source_summary
    first, second = sqlite_source["jobs"]
    job = tdb.get_job(first)
    assert job["phase"] == "finalized" and job["class_section"] == "AIML-A" and job["notes"] == ["note ✓"]
    assert tdb.get_item(first, 1)["student_name"] == "Zoë Fernandes Śrī"
    assert tdb.get_item(first, 2)["review_note"] == "Fake site, confirmed by HOD"
    assert json.loads(tdb.get_item(first, 0)["result"])["status"] == "GENUINE"
    # cross-batch duplicate detection still sees the first batch's registry entries
    assert tdb.history("Udemy", OWNER_ID, exclude_job=second)
    # new rows get fresh ids (sequences were moved past the copied ids)
    assert tdb.create_user("new@college.edu", "New", "h") > 2
    tdb.audit(None, "after_migration")


def test_migration_refuses_a_target_with_data_and_changes_nothing(sqlite_source, databases):
    target = databases.new("target")
    tdb = Database(target)
    tdb.create_user("someone@college.edu", "Someone", "h", role="admin")
    before = T.summary(T.read_dataset(tdb.engine))
    with pytest.raises(MigrationError, match="already contains data"):
        migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)
    assert T.summary(T.read_dataset(tdb.engine)) == before


def test_running_the_migration_twice_is_safe(sqlite_source, databases):
    target = databases.new("target")
    migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)
    snapshot = T.summary(T.read_dataset(Database(target).engine))
    with pytest.raises(MigrationError, match="already contains data"):
        migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)
    assert T.summary(T.read_dataset(Database(target).engine)) == snapshot


def test_a_failure_half_way_rolls_back_completely(sqlite_source, databases, monkeypatch):
    target = databases.new("target")
    real_insert = T.insert

    def failing_insert(table):  # noqa: ANN001, ANN202
        if table.name == "items":  # users and jobs are already copied at this point
            raise RuntimeError("connection lost (simulated)")
        return real_insert(table)

    monkeypatch.setattr(T, "insert", failing_insert)
    with pytest.raises(RuntimeError):
        migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)
    monkeypatch.setattr(T, "insert", real_insert)
    assert T.is_empty(Database(target).engine)
    # and once the problem is gone, the same command works
    assert migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)["status"] == "ok"


def test_verification_mismatch_rolls_back(sqlite_source, databases, monkeypatch):
    """If what was written differs from what was read, nothing is committed."""
    target = databases.new("target")
    real = T._normalise_value
    calls = {"n": 0}

    def corrupt_readback(col, value):  # noqa: ANN001, ANN202
        calls["n"] += 1
        out = real(col, value)
        return out + "!" if col.name == "student_name" and isinstance(out, str) and calls.get("armed") else out

    dataset = T.read_dataset(create_engine(sqlite_source["url"]))
    monkeypatch.setattr(T, "_normalise_value", corrupt_readback)
    calls["armed"] = True
    with pytest.raises(T.TransferError, match="rolled back"):
        T.load_dataset(Database(target).engine, dataset, replace=False)
    monkeypatch.setattr(T, "_normalise_value", real)
    assert T.is_empty(Database(target).engine)


def test_migrates_an_older_schema_and_cleans_problem_values(tmp_path, databases):
    """Schema version 2 (columns missing), a NUL character from a student sheet, and a
    link to a deleted account (the old file was made without foreign-key checks)."""
    path = tmp_path / "data" / "certverify.db"
    db = Database(f"sqlite:///{path}")
    uid = db.create_user("hod@college.edu", "HOD", "h", role="admin")
    db.create_job("f" * 32, uid, "sheet", "Old", [], [{"source": "Row 2", "student_name": "Kavya"}])
    db.engine.dispose()
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys=OFF")
    con.execute("ALTER TABLE jobs DROP COLUMN class_section")
    con.execute("ALTER TABLE items DROP COLUMN file_sha256")
    con.execute("UPDATE meta SET value='2'")
    con.execute("UPDATE items SET student_name = 'Kav' || char(0) || 'ya', reviewed_by = 99")
    con.commit()
    con.close()

    target = databases.new("target")
    report = migrate(f"sqlite:///{path}", target, str(tmp_path / "data"), log=lambda _: None)
    assert report["source_schema_version"] == 2
    assert any("items.reviewed_by" in n for n in report["repairs"])
    tdb = Database(target)
    item = tdb.get_item("f" * 32, 0)
    assert item["student_name"] == "Kavya" and item["reviewed_by"] is None
    assert tdb.get_job("f" * 32)["class_section"] == ""
    assert tdb.schema_version() == 3


def test_items_without_their_batch_are_refused(tmp_path, databases):
    path = tmp_path / "data" / "certverify.db"
    db = Database(f"sqlite:///{path}")
    db.create_user("hod@college.edu", "HOD", "h", role="admin")
    db.engine.dispose()
    eng = create_engine(f"sqlite:///{path}")
    with eng.begin() as c:
        c.execute(text("INSERT INTO items (job_id, idx, state, source, student_name, student_email, roll_number, "
                       "claimed_course, link, file_name, name_from_filename, review_note) VALUES "
                       "('9999', 0, 'pending', 's', '', '', '', '', '', '', 0, '')"))
    eng.dispose()
    target = databases.new("target")
    with pytest.raises(MigrationError, match="missing jobs"):
        migrate(f"sqlite:///{path}", target, str(tmp_path / "data"), log=lambda _: None)
    assert T.is_empty(Database(target).engine)


def test_rollback_path_copies_back_to_sqlite(sqlite_source, databases, tmp_path):
    """Documented rollback after data was added in PostgreSQL: copy it back to a new SQLite file."""
    target = databases.new("target")
    migrate(sqlite_source["url"], target, str(sqlite_source["data_dir"]), log=lambda _: None)
    Database(target).audit(None, "work_done_after_switching")
    back = f"sqlite:///{tmp_path / 'back' / 'certverify.db'}"
    report = migrate(target, back, str(tmp_path / "back"), log=lambda _: None)
    assert report["status"] == "ok"
    assert T.summary(T.read_dataset(Database(back).engine)) == T.summary(T.read_dataset(Database(target).engine))


def test_cli_migrate_db(sqlite_source, databases, monkeypatch, capsys):
    import run

    target = databases.new("target")
    monkeypatch.setenv("DATA_DIR", str(sqlite_source["data_dir"]))
    monkeypatch.setenv("DATABASE_URL", target)
    monkeypatch.setattr(sys, "argv", ["run.py", "migrate-db", "--port", "8797", "--target", target])
    run.main()
    out = capsys.readouterr().out
    assert "Migration complete and verified" in out and "put # in front of DATABASE_URL" in out
    assert Database(target).get_user_by_email("hod@college.edu")["role"] == "admin"
