"""Backup and restore (administrators only, all local, no cloud).

A backup is one ZIP file:

    manifest.json        what is inside, with a SHA-256 for every file
    database.sqlite3     a consistent copy of the database (accounts, batches,
                         results, teacher decisions, settings, activity log)
    branding/logo.png    the institution logo, if one was uploaded
    uploads/...          only if "include uploaded certificates" was ticked

It is built in memory (no temporary files). Restoring checks everything before
changing anything: file names, sizes, hashes, the database's integrity, its
tables and version, and that it contains an active administrator. A safety
backup of the current data is written to data/backups/ first.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from .db import SCHEMA_VERSION, Database
from .settings import LOGO_NAME, branding_dir, logo_path
from .storage import Storage

FORMAT = 1
APP = "certverify"
DB_NAME = "database.sqlite3"
LOGO_ENTRY = f"branding/{LOGO_NAME}"
_UPLOAD_RE = re.compile(r"^uploads/([0-9a-f]{32}/[0-9]{1,6}(?:-[a-z]{1,12})?\.[a-z0-9]{1,5})$")
REQUIRED_TABLES = {"meta", "users", "jobs", "items", "registry", "audit_log"}
MAX_TOTAL_BYTES = 2 * 1024 ** 3
MAX_UPLOADS_IN_BACKUP = 1024 ** 3


class BackupError(Exception):
    pass


def supported(db: Database) -> bool:
    return db.url.startswith("sqlite") and ":memory:" not in db.url


def _sqlite_bytes(db: Database) -> bytes:
    raw = db.engine.raw_connection()
    try:
        live: sqlite3.Connection = raw.driver_connection  # type: ignore[assignment]
        mem = sqlite3.connect(":memory:")
        try:
            live.backup(mem)
            return _rollback_header(mem.serialize())
        finally:
            mem.close()
    finally:
        raw.close()


def _rollback_header(data: bytes) -> bytes:
    """A copy of a WAL-mode database keeps 'WAL' in its header (bytes 18-19), and
    SQLite cannot open such an image in memory. Mark it as a plain rollback-journal
    database: the content is unchanged."""
    if len(data) >= 20 and data[:16] == b"SQLite format 3\x00" and data[18:20] == b"\x02\x02":
        data = data[:18] + b"\x01\x01" + data[20:]
    return data


def create_backup(db: Database, data_dir: str, storage_dir: str | None = None, include_files: bool = False) -> bytes:
    if not supported(db):
        raise BackupError("Backups from this screen work with the built-in SQLite database only.")
    files: dict[str, bytes] = {DB_NAME: _sqlite_bytes(db)}
    logo = logo_path(data_dir)
    if logo.is_file():
        files[LOGO_ENTRY] = logo.read_bytes()
    if include_files and storage_dir:
        root = Path(storage_dir)
        total = 0
        for path in sorted(root.glob("*/*")):
            key = f"{path.parent.name}/{path.name}"
            entry = f"uploads/{key}"
            if path.is_file() and _UPLOAD_RE.match(entry):
                total += path.stat().st_size
                if total > MAX_UPLOADS_IN_BACKUP:
                    raise BackupError("The uploaded certificates are too large to include (over 1 GB). "
                                      "Make the backup without them.")
                files[entry] = path.read_bytes()
    manifest = {
        "app": APP, "format": FORMAT, "schema_version": db.schema_version(),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "includes_uploaded_files": include_files,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def backup_filename() -> str:
    return f"certificate-verifier-backup-{datetime.now().strftime('%Y-%m-%d-%H%M')}.zip"


def _read_and_validate(data: bytes) -> tuple[dict, dict[str, bytes]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BackupError("This is not a backup ZIP file.") from exc
    with zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if "manifest.json" not in names:
            raise BackupError("This ZIP is not a Certificate Verifier backup (manifest.json is missing).")
        if len(names) != len(set(names)):
            raise BackupError("The backup contains duplicate entries.")
        total = 0
        for info in infos:
            name = info.filename
            if name != "manifest.json" and name not in (DB_NAME, LOGO_ENTRY) and not _UPLOAD_RE.match(name):
                raise BackupError(f"The backup contains an unexpected file: {name[:80]}")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise BackupError("The backup is too large.")
            if info.compress_size and info.file_size / info.compress_size > 200:
                raise BackupError("The backup looks damaged (suspicious compression).")
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise BackupError("The backup's manifest is damaged.") from exc
        if not isinstance(manifest, dict) or manifest.get("app") != APP or manifest.get("format") != FORMAT:
            raise BackupError("This ZIP was not made by Certificate Verifier.")
        listed = manifest.get("files")
        if not isinstance(listed, dict) or DB_NAME not in listed:
            raise BackupError("The backup does not contain a database.")
        if set(listed) != set(names) - {"manifest.json"}:
            raise BackupError("The backup's contents do not match its manifest.")
        files = {}
        for name, expected in listed.items():
            content = zf.read(name)
            if hashlib.sha256(content).hexdigest() != expected:
                raise BackupError(f"The backup is damaged: {name} does not match its checksum.")
            files[name] = content
    return manifest, files


def _open_db(data: bytes) -> sqlite3.Connection:
    if data[:16] != b"SQLite format 3\x00":
        raise BackupError("The database in the backup is not an SQLite database.")
    mem = sqlite3.connect(":memory:")
    try:
        mem.deserialize(_rollback_header(data))
        if mem.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("The database in the backup is damaged (integrity check failed).")
        tables = {r[0] for r in mem.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables >= REQUIRED_TABLES:
            raise BackupError("The database in the backup is missing required tables.")
        row = mem.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        version = int(row[0]) if row and str(row[0]).isdigit() else 0
        if version < 2 or version > SCHEMA_VERSION:
            raise BackupError(f"The backup is from an unsupported version (database version {version}). "
                              "Update the app before restoring it.")
        admins = mem.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0]
        if not admins:
            raise BackupError("The backup has no active administrator account, so nobody could sign in.")
    except sqlite3.DatabaseError as exc:
        mem.close()
        raise BackupError("The database in the backup could not be opened.") from exc
    except BackupError:
        mem.close()
        raise
    return mem


def inspect_backup(data: bytes) -> dict:
    """Validate without changing anything; returns a short description."""
    manifest, files = _read_and_validate(data)
    mem = _open_db(files[DB_NAME])
    try:
        counts = {t: mem.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608 - fixed names
                  for t in ("users", "jobs", "items")}
    finally:
        mem.close()
    return {"created_at": manifest.get("created_at", ""), "uploads": sum(n.startswith("uploads/") for n in files),
            **counts}


def restore_backup(db: Database, data_dir: str, storage: Storage, data: bytes) -> dict:
    manifest, files = _read_and_validate(data)
    mem = _open_db(files[DB_NAME])
    try:
        # Safety copy of the current state first.
        safety_dir = Path(data_dir) / "backups"
        safety_dir.mkdir(parents=True, exist_ok=True)
        safety = safety_dir / f"before-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
        safety.write_bytes(create_backup(db, data_dir))

        raw = db.engine.raw_connection()
        try:
            mem.backup(raw.driver_connection)  # type: ignore[arg-type]
        finally:
            raw.close()
    finally:
        mem.close()
    db.engine.dispose()
    db.prepare()  # bring an older backup up to the current schema

    logo = logo_path(data_dir)
    if LOGO_ENTRY in files:
        branding_dir(data_dir).mkdir(parents=True, exist_ok=True)
        logo.write_bytes(files[LOGO_ENTRY])
    else:
        logo.unlink(missing_ok=True)
    restored_files = 0
    for name, content in files.items():
        m = _UPLOAD_RE.match(name)
        if m:
            storage.put(m.group(1), content)
            restored_files += 1
    return {"created_at": manifest.get("created_at", ""), "safety_backup": str(safety), "files": restored_files}
