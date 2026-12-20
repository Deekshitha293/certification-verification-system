"""Backup and restore (administrators only, all local, no cloud).

Works the same for PostgreSQL and SQLite: the app exports every table itself, so no
external tool (pg_dump) has to be installed or match versions. A backup is one ZIP:

    manifest.json              what is inside: a SHA-256 for every file, plus the row
                               count and a SHA-256 of the rows of every table
    database/<table>.json      the rows of each table (accounts, batches, results,
                               teacher decisions, registry, settings, activity log)
    branding/logo.png          the institution logo, if one was uploaded
    uploads/...                only if "include uploaded certificates" was ticked

Restoring checks everything before changing anything: file names, sizes, checksums,
every row's types and lengths, relationships between tables, the version, and that an
active administrator exists. A safety backup of the current data is written to
data/backups/ first, and the data is swapped in ONE transaction that is verified
(row counts + checksums) before it is committed; on any problem nothing changes.

Backups made by earlier versions (format 1: an SQLite database file) can still be
restored, also into PostgreSQL.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Boolean, Integer

from . import transfer as T
from .db import SCHEMA_VERSION, Database
from .settings import LOGO_NAME, branding_dir, logo_path
from .storage import Storage

FORMAT = 2
READABLE_FORMATS = (1, 2)
APP = "certverify"
OLD_DB_NAME = "database.sqlite3"  # format 1
TABLE_ENTRY = "database/{}.json"
LOGO_ENTRY = f"branding/{LOGO_NAME}"
_UPLOAD_RE = re.compile(r"^uploads/([0-9a-f]{32}/[0-9]{1,6}(?:-[a-z]{1,12})?\.[a-z0-9]{1,5})$")
_TABLE_ENTRIES = {TABLE_ENTRY.format(t.name): t for t in T.TABLES}
MAX_TOTAL_BYTES = 2 * 1024 ** 3
MAX_UPLOADS_IN_BACKUP = 1024 ** 3


class BackupError(Exception):
    pass


def supported(db: Database) -> bool:
    return ":memory:" not in db.url


# ------------------------------------------------------------------ create

def _table_json(table, rows: list[dict]) -> bytes:  # noqa: ANN001
    cols = [c.name for c in table.columns]
    body = {"table": table.name, "columns": cols, "rows": [[r[c] for c in cols] for r in rows]}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def create_backup(db: Database, data_dir: str, storage_dir: str | None = None, include_files: bool = False) -> bytes:
    if not supported(db):
        raise BackupError("This database cannot be backed up from this screen.")
    try:
        dataset = T.read_dataset(db.engine)
    except T.TransferError as exc:
        raise BackupError(str(exc)) from exc
    files: dict[str, bytes] = {TABLE_ENTRY.format(t.name): _table_json(t, dataset[t.name]) for t in T.TABLES}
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
        "app": APP, "format": FORMAT, "schema_version": SCHEMA_VERSION,
        "database": db.engine.dialect.name,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "includes_uploaded_files": include_files,
        "tables": T.summary(dataset),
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


# ------------------------------------------------------------------ read + validate

def _read_zip(data: bytes) -> tuple[dict, dict[str, bytes]]:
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
            known = name in ("manifest.json", OLD_DB_NAME, LOGO_ENTRY) or name in _TABLE_ENTRIES
            if not known and not _UPLOAD_RE.match(name):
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
        if (not isinstance(manifest, dict) or manifest.get("app") != APP
                or manifest.get("format") not in READABLE_FORMATS):
            raise BackupError("This ZIP was not made by Certificate Verifier.")
        listed = manifest.get("files")
        if not isinstance(listed, dict):
            raise BackupError("The backup's manifest is damaged.")
        if set(listed) != set(names) - {"manifest.json"}:
            raise BackupError("The backup's contents do not match its manifest.")
        files = {}
        for name, expected in listed.items():
            content = zf.read(name)
            if hashlib.sha256(content).hexdigest() != expected:
                raise BackupError(f"The backup is damaged: {name} does not match its checksum.")
            files[name] = content
    return manifest, files


def _rows_from_json(table, content: bytes) -> list[dict]:  # noqa: ANN001
    try:
        body = json.loads(content)
        cols, rows = body["columns"], body["rows"]
    except (ValueError, UnicodeDecodeError, KeyError, TypeError) as exc:
        raise BackupError(f"The backup's {table.name} data is damaged.") from exc
    known = {c.name: c for c in table.columns}
    if not isinstance(cols, list) or not set(cols) <= set(known) or not isinstance(rows, list):
        raise BackupError(f"The backup's {table.name} data has unexpected columns.")
    out = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(cols):
            raise BackupError(f"The backup's {table.name} data is damaged.")
        values = dict(zip(cols, row, strict=True))
        out.append({name: values[name] if name in values else T._default(col) for name, col in known.items()})
    return out


def _check_json_types(table, rows: list[dict]) -> None:  # noqa: ANN001
    # JSON has no separate int/bool: make sure a stray 1 is not taken for True or the reverse.
    for col in table.columns:
        for r in rows:
            v = r[col.name]
            if v is None:
                continue
            if isinstance(col.type, Boolean) and not isinstance(v, bool):
                raise BackupError(f"The backup's {table.name}.{col.name} data has the wrong type.")
            if isinstance(col.type, Integer) and (isinstance(v, bool) or not isinstance(v, int)):
                raise BackupError(f"The backup's {table.name}.{col.name} data has the wrong type.")


def _dataset(manifest: dict, files: dict[str, bytes]) -> T.Dataset:
    """Turn a validated ZIP into a dataset in the current schema, and check it."""
    if manifest["format"] == 1:
        if OLD_DB_NAME not in files:
            raise BackupError("The backup does not contain a database.")
        try:
            engine = T.sqlite_bytes_engine(files[OLD_DB_NAME])
            version = T.source_schema_version(engine)
            if version < 2 or version > SCHEMA_VERSION:
                raise BackupError(f"The backup is from an unsupported version (database version {version}). "
                                  "Update the app before restoring it.")
            dataset = T.read_dataset(engine)
            engine.dispose()
        except T.TransferError as exc:
            raise BackupError(f"The database in the backup could not be read: {exc}") from exc
    else:
        version = manifest.get("schema_version")
        if not isinstance(version, int) or version < 2 or version > SCHEMA_VERSION:
            raise BackupError(f"The backup is from an unsupported version (database version {version}). "
                              "Update the app before restoring it.")
        dataset = {}
        for entry, table in _TABLE_ENTRIES.items():
            if entry not in files:
                raise BackupError(f"The backup is missing the {table.name} table.")
            rows = _rows_from_json(table, files[entry])
            _check_json_types(table, rows)
            dataset[table.name] = rows
        expected = manifest.get("tables")
        if not isinstance(expected, dict):
            raise BackupError("The backup's manifest is damaged.")
        for table in T.TABLES:
            listed = expected.get(table.name) or {}
            if listed.get("rows") != len(dataset[table.name]):
                raise BackupError(f"The backup is damaged: the {table.name} row count does not match.")
    try:
        T.validate(dataset, require_admin=True)
    except T.TransferError as exc:
        raise BackupError(f"The backup cannot be restored: {exc}") from exc
    return dataset


def inspect_backup(data: bytes) -> dict:
    """Validate without changing anything; returns a short description."""
    manifest, files = _read_zip(data)
    dataset = _dataset(manifest, files)
    return {"created_at": manifest.get("created_at", ""), "uploads": sum(n.startswith("uploads/") for n in files),
            **{t: len(dataset[t]) for t in ("users", "jobs", "items")}}


# ------------------------------------------------------------------ restore

def restore_backup(db: Database, data_dir: str, storage: Storage, data: bytes) -> dict:
    manifest, files = _read_zip(data)
    dataset = _dataset(manifest, files)

    # Safety copy of the current state first.
    safety_dir = Path(data_dir) / "backups"
    safety_dir.mkdir(parents=True, exist_ok=True)
    safety = safety_dir / f"before-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
    safety.write_bytes(create_backup(db, data_dir))

    try:
        T.load_dataset(db.engine, dataset, replace=True)
    except T.TransferError as exc:
        raise BackupError(str(exc)) from exc
    except Exception as exc:  # database refused something: the transaction was rolled back
        raise BackupError("The database refused the backup's data; everything was rolled back.") from exc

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
