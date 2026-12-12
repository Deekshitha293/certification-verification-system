"""Background processing of batches."""

from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor

from .db import DONE, FAILED, Database
from .engine import Context, finalize_batch, verify
from .models import Result, Submission
from .net import Fetcher

log = logging.getLogger(__name__)


class JobRunner:
    def __init__(self, db: Database, fetcher: Fetcher, worker_threads: int = 6, inline: bool = False) -> None:
        self.db = db
        self.fetcher = fetcher
        self.worker_threads = max(1, worker_threads)
        self.inline = inline
        self._jobs = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")

    def submit(self, kind: str, title: str, submissions: list[Submission], notes: list[str]) -> str:
        job_id = uuid.uuid4().hex
        self.db.create_job(job_id, kind, title, len(submissions), notes)
        if self.inline:
            self._run(job_id, submissions)
        else:
            self._jobs.submit(self._run, job_id, submissions)
        return job_id

    def _run(self, job_id: str, submissions: list[Submission]) -> None:
        ctx = Context(self.fetcher)
        try:
            results: list[Result] = [None] * len(submissions)  # type: ignore[list-item]

            def work(i: int) -> None:
                r = verify(submissions[i], ctx, index=i)
                submissions[i].file_bytes = None  # free memory early
                results[i] = r
                self.db.save_result(job_id, i, r.status, r.to_dict())

            if self.inline or self.worker_threads == 1:
                for i in range(len(submissions)):
                    work(i)
            else:
                with ThreadPoolExecutor(max_workers=self.worker_threads, thread_name_prefix="verify") as pool:
                    list(pool.map(work, range(len(submissions))))

            def history(platform: str, cid: str) -> list[dict]:
                return self.db.history(platform, cid, exclude_job=job_id)

            finalize_batch(results, history)
            for r in results:
                self.db.save_result(job_id, r.index, r.status, r.to_dict(), count=False)
                if r.certificate_id and r.student_name:
                    self.db.register(r.platform, r.certificate_id, r.student_name, job_id, r.source)
            self.db.finish_job(job_id, DONE)
        except Exception:
            log.exception("job %s failed", job_id)
            self.db.finish_job(job_id, FAILED, "Processing failed unexpectedly. Please try again.")
