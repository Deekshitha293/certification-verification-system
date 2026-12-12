"""File storage for uploaded certificates.

Default: a local folder (STORAGE_DIR, inside DATA_DIR), ₹0. The `Storage`
interface is small on purpose so an object-storage backend (S3, Cloudflare R2,
MinIO, Google Cloud Storage) can be added later without touching the rest of
the app: implement `put`, `get`, `delete_prefix` and register it in
`make_storage`. No cloud backend is included or required.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from pathlib import Path
from typing import Protocol

# keys look like "<32 hex job id>/<item index>[-official].<ext>"
_KEY_RE = re.compile(r"^[0-9a-f]{32}/[0-9]{1,6}(?:-[a-z]{1,12})?\.[a-z0-9]{1,5}$")
_PREFIX_RE = re.compile(r"^[0-9a-f]{32}$")


class StorageError(Exception):
    pass


class Storage(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete_prefix(self, prefix: str) -> None: ...


def make_key(job_id: str, idx: int, file_name: str, suffix: str = "") -> str:
    ext = os.path.splitext(file_name.lower())[1].lstrip(".")
    ext = re.sub(r"[^a-z0-9]", "", ext)[:5] or "bin"
    return f"{job_id}/{idx}{'-' + suffix if suffix else ''}.{ext}"


class LocalStorage:
    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if not _KEY_RE.match(key):
            raise StorageError("invalid storage key")
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise StorageError("invalid storage key")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        with contextlib.suppress(OSError):  # Windows has no chmod
            tmp.chmod(0o600)
        os.replace(tmp, path)

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as exc:
            raise StorageError("file not found") from exc

    def exists(self, key: str) -> bool:
        try:
            return self._path(key).is_file()
        except StorageError:
            return False

    def delete_prefix(self, prefix: str) -> None:
        if not _PREFIX_RE.match(prefix):
            raise StorageError("invalid prefix")
        shutil.rmtree(self.root / prefix, ignore_errors=True)


def make_storage(backend: str, local_dir: str) -> Storage:
    if backend == "local":
        return LocalStorage(local_dir)
    raise StorageError(f"Unknown STORAGE_BACKEND '{backend}'. Only 'local' is available in this version.")
