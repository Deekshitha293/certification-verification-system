"""Local background processing (no Redis/Celery needed).

Batches are stored in the database as a queue: every certificate is an item in
state "pending" until it is checked, and uploaded files live in local storage.
A worker claims a job with a time-limited lease, checks its pending items and
renews the lease as it goes. Because everything is persisted:

* a restart resumes unfinished batches (the lease simply expires),
* the worker can run inside the web process (default) or as a separate process
  (`python run.py worker`), several at once if needed,
* re-checking one certificate is just "mark it pending and queue the job".

At institutional scale this can be swapped for Redis + RQ/Celery behind the
same `JobService.submit` call; that is an optional upgrade, not a requirement.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import cv2

from .db import CHECKED, DONE, FAILED, FINALIZED, QUEUED, RUNNING, Database, new_job_id, now
from .engine import Context, finalize_batch, verify, visual_compare
from .extract import first_page_image
from .models import Result, Submission
from .net import Fetcher
from .storage import Storage, StorageError, make_key

log = logging.getLogger(__name__)

LEASE_SECONDS = 45  # an interrupted batch is resumed this long after its worker stopped
HEARTBEAT_SECONDS = 15


class JobService:
    def __init__(self, db: Database, storage: Storage, fetcher: Fetcher, worker_threads: int = 4,
                 keep_files: bool = True) -> None:
        self.db = db
        self.storage = storage
        self.fetcher = fetcher
        self.worker_threads = max(1, worker_threads)
        self.keep_files = keep_files
        self.wakeup = threading.Event()
        # Unique per service instance, so two workers (threads, processes or PCs) sharing one
        # PostgreSQL database can never mistake each other's leases.
        self.worker_id = f"{socket.gethostname()[:30]}-{os.getpid()}-{secrets.token_hex(4)}"
        self._draft_lock = threading.Lock()
        # Serves synthetic "official" copies for demo batches (see demo.py); never the internet.
        self.demo_fetcher: object | None = None

    # ------------------------------------------------------------ submitting
    def _store(self, job_id: str, start: int, submissions: list[Submission]) -> list[dict]:
        rows = []
        for i, s in enumerate(submissions, start=start):
            key = None
            if s.file_bytes:
                key = make_key(job_id, i, s.file_name)
                self.storage.put(key, s.file_bytes)
            rows.append(dict(source=s.source[:300], student_name=s.student_name[:200],
                             student_email=s.student_email[:254], roll_number=s.roll_number[:100],
                             claimed_course=s.claimed_course[:300], link=s.link[:2000],
                             file_name=s.file_name[:300], file_key=key, name_from_filename=s.name_from_filename))
        return rows

    def submit(self, user_id: int | None, kind: str, title: str, submissions: list[Submission],
               notes: list[str], *, draft: bool = False, class_section: str = "", is_demo: bool = False) -> str:
        job_id = new_job_id()
        rows = self._store(job_id, 0, submissions)
        self.db.create_job(job_id, user_id, kind, title, notes, rows, draft=draft, class_section=class_section,
                           is_demo=is_demo)
        if not draft:
            self.wakeup.set()
        return job_id

    def add_to_draft(self, job_id: str, submissions: list[Submission], notes: list[str]) -> None:
        # Files are stored under their item numbers before the rows are written, so two
        # uploads into the same draft must not overlap; the database re-checks the numbers.
        with self._draft_lock:
            start = self.db.next_index(job_id)
            rows = self._store(job_id, start, submissions)
            self.db.append_items(job_id, rows, notes, expected_start=start)

    def start(self, job_id: str) -> None:
        """Draft -> processing."""
        self.db.update_job(job_id, status=QUEUED, phase="active")
        self.wakeup.set()

    def recheck(self, job_id: str, idx: int | None = None, idxs: list[int] | None = None) -> bool:
        """Check one item, some items or every item again (e.g. after the issuer was
        unreachable). Returns False if the batch was finalized meanwhile (nothing changes)."""
        ok = self.db.mark_for_recheck(job_id, [idx] if idx is not None else idxs)
        if ok:
            self.wakeup.set()
        return ok

    def delete(self, job_id: str) -> None:
        self.db.delete_job(job_id)
        try:
            self.storage.delete_prefix(job_id)
        except StorageError:
            log.warning("could not delete files of job %s", job_id)

    def delete_files(self, job_id: str) -> None:
        """Remove a batch's uploaded certificates (and official copies) but keep its
        results, fingerprints and teacher decisions."""
        for item in self.db.all_items(job_id):
            if item["file_key"] or item["official_image_key"]:
                self.db.update_item(job_id, item["idx"], file_key=None, official_image_key=None)
        try:
            self.storage.delete_prefix(job_id)
        except StorageError:
            log.warning("could not delete files of job %s", job_id)
        self.db.update_job(job_id, files_deleted_at=now())

    def retention_tick(self) -> int:
        from .settings import load

        removed = self.apply_retention(load(self.db)["retention"])
        if removed:
            log.info("retention: deleted uploaded files of %d batch(es)", removed)
        return removed

    def apply_retention(self, retention: str) -> int:
        """Delete uploaded files according to the administrator's retention setting.
        Returns the number of batches whose files were removed."""
        if retention == "keep":
            return 0
        cutoff = None
        if retention.isdigit():
            cutoff = (datetime.now(UTC) - timedelta(days=int(retention))).isoformat(timespec="seconds")
        removed = 0
        for job in self.db.jobs_with_files():
            if job["status"] in (QUEUED, RUNNING):
                continue
            due = (retention == "finalize" and job["phase"] == FINALIZED) or \
                (cutoff is not None and job["created_at"] < cutoff)
            if due:
                self.delete_files(job["id"])
                removed += 1
        return removed

    # ------------------------------------------------------------ working
    def run_pending(self) -> bool:
        """Process one queued job if there is one. Returns True if work was done."""
        job_id = self.db.claim_job(self.worker_id, LEASE_SECONDS)
        if not job_id:
            return False
        stop = threading.Event()

        def heartbeat() -> None:
            while not stop.wait(HEARTBEAT_SECONDS):
                self.db.renew_lease(job_id, self.worker_id, LEASE_SECONDS)

        threading.Thread(target=heartbeat, name="lease-heartbeat", daemon=True).start()
        try:
            self._process(job_id)
            if not self.db.finish_job(job_id, DONE, worker_id=self.worker_id):
                log.warning("job %s: lease was taken over by another worker; leaving it to them", job_id)
            elif self.db.pending_items(job_id):  # "Check again" pressed during finalisation
                self.db.requeue_job(job_id)
        except Exception:
            log.exception("job %s failed", job_id)
            self.db.finish_job(job_id, FAILED, "Processing failed unexpectedly. Use 'Check again' to retry.",
                               worker_id=self.worker_id)
        finally:
            stop.set()
        return True

    def _process(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        fetcher = self.fetcher
        if job and job.get("is_demo"):
            if self.demo_fetcher is None:
                from .demo import DemoFetcher

                self.demo_fetcher = DemoFetcher()
            fetcher = self.demo_fetcher
        ctx = Context(fetcher)  # type: ignore[arg-type]
        pending = self.db.pending_items(job_id)

        def work(item: dict) -> None:
            data = None
            if item["file_key"]:
                try:
                    data = self.storage.get(item["file_key"])
                except StorageError:
                    log.warning("job %s item %d: stored file missing", job_id, item["idx"])
            sub = Submission(source=item["source"], student_name=item["student_name"],
                             student_email=item["student_email"], roll_number=item["roll_number"],
                             claimed_course=item["claimed_course"], link=item["link"],
                             file_name=item["file_name"], file_bytes=data,
                             name_from_filename=bool(item["name_from_filename"]))
            artifacts: dict = {}
            result = verify(sub, ctx, index=item["idx"], artifacts=artifacts)
            if data is None and item["file_key"]:
                result.add("review", "FILE_MISSING", "The uploaded file is no longer stored; it could not be checked.")
            official_key = self._save_official(job_id, item["idx"], artifacts.get("official_image"))
            payload = result.to_dict()
            self.db.update_item(job_id, item["idx"], state=CHECKED, auto_status=result.status,
                                base_result=_dumps(payload), result=_dumps(payload),
                                official_image_key=official_key, checked_at=now(),
                                file_sha256=result.technical.get("file_sha256"),
                                image_hash=result.technical.get("image_hash"))

        # Loop: a teacher may press "Check again" on an item while this job runs.
        while pending:
            with ThreadPoolExecutor(max_workers=self.worker_threads, thread_name_prefix="verify") as pool:
                list(pool.map(work, pending))
            pending = self.db.pending_items(job_id)
        self._finalize(job_id)

    def _images_match(self):  # noqa: ANN202
        """Pixel-level confirmation for two submissions whose page hashes are close."""
        cache: dict[tuple[str, int], object] = {}

        def load(ref: tuple[str, int]) -> object:
            if ref not in cache:
                item = self.db.get_item(*ref)
                image = None
                if item and item["file_key"]:
                    try:
                        image = first_page_image(item["file_name"], self.storage.get(item["file_key"]))
                    except StorageError:
                        image = None
                cache[ref] = image
            return cache[ref]

        def match(a: tuple[str, int], b: tuple[str, int]) -> bool:
            ia, ib = load(a), load(b)
            if ia is None or ib is None:
                return False
            state, _ = visual_compare(ia, ib, "")  # type: ignore[arg-type]
            return state == "identical"

        return match

    def _save_official(self, job_id: str, idx: int, image: object) -> str | None:
        if image is None or not self.keep_files:
            return None
        ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return None
        key = make_key(job_id, idx, "x.jpg", suffix="official")
        self.storage.put(key, jpg.tobytes())
        return key

    def _finalize(self, job_id: str) -> None:
        """Batch-level checks (duplicates, seen before) from the stored per-item results."""
        rows = [r for r in self.db.all_items(job_id) if r["state"] == CHECKED and r["base_result"]]
        results = [Result.from_dict(_loads(r["base_result"])) for r in rows]

        def history(platform: str, cid: str) -> list[dict]:
            return self.db.history(platform, cid, exclude_job=job_id)

        finalize_batch(results, history, earlier=self.db.fingerprints(exclude_job=job_id),
                       images_match=self._images_match(), job_id=job_id)
        for r in results:
            self.db.update_item(job_id, r.index, auto_status=r.status, result=_dumps(r.to_dict()))
        self.db.register(job_id, [dict(platform=r.platform, cert_id=r.certificate_id, idx=r.index,
                                       student_name=r.student_name, source=r.source,
                                       file_sha256=r.technical.get("file_sha256"),
                                       image_hash=r.technical.get("image_hash"))
                                  for r in results if r.certificate_id or r.technical.get("file_sha256")])
        if not self.keep_files:
            for row in rows:
                if row["file_key"]:
                    self.db.update_item(job_id, row["idx"], file_key=None)
            with contextlib.suppress(StorageError):
                self.storage.delete_prefix(job_id)


class Worker(threading.Thread):
    """Background thread that keeps processing queued jobs."""

    def __init__(self, service: JobService, poll_seconds: float = 3.0) -> None:
        super().__init__(name="certverify-worker", daemon=True)
        self.service = service
        self.poll_seconds = poll_seconds
        self.stopping = threading.Event()

    def run(self) -> None:
        log.info("background worker started (%s)", self.service.worker_id)
        last_retention = 0.0
        while not self.stopping.is_set():
            if time.monotonic() - last_retention > 3600:
                last_retention = time.monotonic()
                try:
                    self.service.retention_tick()
                except Exception:
                    log.exception("retention check failed")
            try:
                busy = self.service.run_pending()
            except Exception:
                log.exception("worker loop error")
                busy = False
            if not busy:
                self.service.wakeup.wait(self.poll_seconds)
                self.service.wakeup.clear()

    def stop(self) -> None:
        self.stopping.set()
        self.service.wakeup.set()


def _dumps(data: dict) -> str:
    return json.dumps(data)


def _loads(text: str) -> dict:
    return json.loads(text)


def drain(service: JobService) -> None:
    """Process everything queued, synchronously (tests and CLI)."""
    while service.run_pending():
        pass


__all__ = ["JobService", "Worker", "drain"]
