"""Move the data from the built-in SQLite database into PostgreSQL (or back).

    python run.py migrate-db                      SQLite in DATA_DIR -> DATABASE_URL
    python run.py migrate-db --source URL --target URL

Safety rules, in order:

1. The source is opened READ-ONLY and is never changed. Before anything else a copy of
   the SQLite file is written to data/backups/pre-migration-<time>.sqlite3, with its
   SHA-256, and the copy is re-opened and checked.
2. The target must be empty (no accounts, batches or activity). The migration never
   overwrites data; running it a second time is refused, so it is safe to repeat.
3. All rows are validated first (types, lengths, relationships, an active admin).
4. Everything is copied in ONE transaction, then read back inside that transaction and
   compared table by table (row count + SHA-256 of all rows). Any difference -> rollback,
   the target stays empty. After commit the relationships are checked again by the
   database, and the id sequences are checked.
5. A report (JSON + text) is written to data/backups/migration-report-<time>.*

Rollback: the original SQLite file is untouched. Remove DATABASE_URL from .env (or put a
# in front of it) and restart: the app uses SQLite again exactly as before. Data entered
in PostgreSQL afterwards can be copied back with --source <postgres> --target <sqlite>.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from . import transfer as T
from .db import Database, make_engine, normalize_url, safe_url


class MigrationError(Exception):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sqlite_path(url: str) -> Path | None:
    if not url.startswith("sqlite:///"):
        return None
    return Path(url[len("sqlite:///"):])


def backup_sqlite_file(src: Path, backup_dir: Path) -> tuple[Path, str]:
    """Consistent copy of a (possibly WAL-mode) SQLite file, made with SQLite's own
    backup API from a read-only connection, then verified."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"pre-migration-{datetime.now().strftime('%Y%m%d-%H%M%S')}.sqlite3"
    try:
        source = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
        source.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError:
        # A WAL-mode file without its -shm companion cannot be opened read-only; a normal
        # connection that only reads is used instead (it never changes the content).
        source = sqlite3.connect(src)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
            # The copy inherits WAL mode; switch it to a single self-contained file
            # (no -wal/-shm companions that could be lost when the copy is moved).
            target.execute("PRAGMA journal_mode=DELETE").fetchone()
        finally:
            target.close()
    finally:
        source.close()
    check = sqlite3.connect(f"file:{dest.as_posix()}?mode=ro", uri=True)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MigrationError("The backup copy of the SQLite database failed its integrity check.")
    finally:
        check.close()
    digest = _sha256(dest)
    dest.with_suffix(".sha256").write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
    return dest, digest


def _source_engine(url: str, sqlite_copy: Path | None):  # noqa: ANN202
    """SQLite: read the verified backup copy, loaded in memory (the original file is
    never opened again). PostgreSQL: a normal connection, used only for reading."""
    if sqlite_copy is not None:
        return T.sqlite_bytes_engine(sqlite_copy.read_bytes())
    return make_engine(url)


def migrate(source_url: str, target_url: str, data_dir: str, log: Any = print) -> dict:
    """Copy everything from source to target. Returns the report (also written to disk)."""
    source_url, target_url = normalize_url(source_url), normalize_url(target_url)
    if source_url == target_url:
        raise MigrationError("The source and the target are the same database.")
    started = datetime.now(UTC)
    backup_dir = Path(data_dir) / "backups"
    report: dict[str, Any] = {"started_at": started.isoformat(timespec="seconds"), "source": safe_url(source_url),
                              "target": safe_url(target_url), "status": "failed"}

    # 1. backup of the source (SQLite file), the source itself stays read-only
    src_path = sqlite_path(source_url)
    copy = None
    if src_path is not None:
        if not src_path.is_file():
            raise MigrationError(f"The SQLite database was not found: {src_path}")
        original_digest = _sha256(src_path)
        copy, digest = backup_sqlite_file(src_path, backup_dir)
        report["source_backup"] = {"file": str(copy), "sha256": digest}
        log(f"[OK] Backup of the SQLite database: {copy}")

    source = _source_engine(source_url, copy)
    try:
        version = T.source_schema_version(source)
        if version < 2:
            raise MigrationError("The source does not look like a Certificate Verifier database.")
        dataset = T.read_dataset(source)
    except T.TransferError as exc:
        raise MigrationError(str(exc)) from exc
    finally:
        source.dispose()
    report["source_schema_version"] = version
    counts = {k: len(v) for k, v in dataset.items()}
    log("[OK] Read source: " + ", ".join(f"{k} {v}" for k, v in counts.items()))

    # 3. validate (links to deleted accounts are cleared, like the database itself does)
    try:
        report["repairs"] = T.validate(dataset, require_admin=False, repair=True)
    except T.TransferError as exc:
        raise MigrationError(f"The source data cannot be copied safely: {exc}") from exc
    if not any(u["role"] == "admin" and u["is_active"] for u in dataset["users"]):
        report.setdefault("warnings", []).append("No active administrator in the source.")
    for note in report["repairs"]:
        log(f"[NOTE] {note}")
    log("[OK] Source data validated")

    # 2 + 4. target: create the tables, refuse if not empty, copy + verify in one transaction
    target = Database(target_url)
    try:
        if not T.is_empty(target.engine):
            raise MigrationError("The target database already contains data, so nothing was copied. "
                                 "(Was the migration already done? Then you only need DATABASE_URL in .env.)")
        expected = T.summary(dataset)
        try:
            actual = T.load_dataset(target.engine, dataset, replace=False)
        except T.TransferError as exc:
            raise MigrationError(str(exc)) from exc
        log("[OK] Copied and verified inside the transaction (row counts + SHA-256 per table)")

        # 5. independent checks after commit
        orphans = T.check_relationships(target.engine)
        seq_ok = T.next_ids_ok(target.engine)
        reread = T.summary(T.read_dataset(target.engine))
        with target.engine.connect() as c:
            from .db import users

            admins = c.execute(select(users.c.email).where(users.c.role == "admin")).scalars().all()
    finally:
        target.engine.dispose()
    if any(orphans.values()) or not seq_ok or reread != expected:
        raise MigrationError("Post-migration checks failed: "
                             f"orphans={orphans}, sequences_ok={seq_ok}, matches={reread == expected}. "
                             "Keep using SQLite (do not set DATABASE_URL) and report this problem.")
    if src_path is not None and _sha256(src_path) != original_digest:
        report.setdefault("warnings", []).append(
            "The SQLite file's bytes changed while migrating (the app was running, or SQLite tidied its "
            "journal). The copy was taken from the verified backup; if the app was running, stop it, empty "
            "the PostgreSQL database and migrate again.")
    report.update(status="ok", finished_at=datetime.now(UTC).isoformat(timespec="seconds"), tables={
        name: {"source_rows": expected[name]["rows"], "target_rows": actual[name]["rows"],
               "sha256": actual[name]["sha256"], "match": expected[name] == actual[name]} for name in expected},
        relationships=orphans, sequences_ok=seq_ok, admin_accounts=len(admins))
    _write_report(report, backup_dir)
    log("[OK] Relationships checked: no orphan rows; id sequences are past the highest id")
    return report


def _write_report(report: dict, backup_dir: Path) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (backup_dir / f"migration-report-{stamp}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    lines = [f"Certificate Verifier database migration: {report['status'].upper()}",
             f"From: {report['source']}", f"To:   {report['target']}",
             f"Started {report['started_at']}  finished {report.get('finished_at', '')}", ""]
    if "source_backup" in report:
        lines += [f"Backup of the original: {report['source_backup']['file']}",
                  f"  SHA-256 {report['source_backup']['sha256']}", ""]
    lines.append(f"{'Table':<12}{'Source':>9}{'Target':>9}  Match")
    for name, t in report.get("tables", {}).items():
        lines.append(f"{name:<12}{t['source_rows']:>9}{t['target_rows']:>9}  {'yes' if t['match'] else 'NO'}")
    lines += ["", f"Orphan rows: {sum(report.get('relationships', {}).values())}",
              f"Id sequences OK: {report.get('sequences_ok')}"]
    lines += [f"Note: {n}" for n in report.get("repairs", [])]
    lines += [f"Warning: {w}" for w in report.get("warnings", [])]
    (backup_dir / f"migration-report-{stamp}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    report["report_file"] = str(backup_dir / f"migration-report-{stamp}.txt")

