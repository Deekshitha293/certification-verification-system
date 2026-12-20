"""Many teachers and several workers at the same time. Synthetic data only.

These run on SQLite by default and on a real PostgreSQL server when TEST_DATABASE_URL is
set (where they matter most: several processes/PCs can share one PostgreSQL database)."""

from __future__ import annotations

import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.exc import IntegrityError

import certverify.jobs as jobs_module
from certverify.db import DONE, RUNNING, Database, new_job_id
from certverify.jobs import JobService, drain
from certverify.models import Submission
from certverify.storage import LocalStorage
from tests.conftest import FakeFetcher


@pytest.fixture
def db(databases):
    database = Database(databases.new("shared"), pool_size=20)
    yield database
    database.engine.dispose()


def _service(db: Database, tmp_path, threads: int = 2) -> JobService:  # noqa: ANN001
    # Offline fetcher: links to unknown sites are judged without any network access.
    return JobService(db, LocalStorage(str(tmp_path / "files")), FakeFetcher(offline=True), worker_threads=threads)


@pytest.fixture
def count_checks(monkeypatch):
    """Counts how often each certificate is verified (must be exactly once)."""
    counter: Counter = Counter()
    lock = threading.Lock()
    real = jobs_module.verify

    def counting(sub, ctx, index=0, artifacts=None):  # noqa: ANN001, ANN202
        with lock:
            counter[sub.source] += 1
        return real(sub, ctx, index=index, artifacts=artifacts)

    monkeypatch.setattr(jobs_module, "verify", counting)
    return counter


def test_only_one_worker_can_claim_a_job(db):
    job = new_job_id()
    db.create_job(job, None, "single", "t", [], [{"source": "s"}])
    barrier = threading.Barrier(12)

    def claim(i: int):  # noqa: ANN202
        barrier.wait()
        return db.claim_job(f"worker-{i}", 45)

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(claim, range(12)))
    assert [r for r in results if r] == [job]


def test_many_teachers_and_workers_at_once(db, tmp_path, count_checks):
    """8 teachers submit 5 batches each while 3 independent workers process the queue:
    every certificate is checked exactly once and every batch finishes."""
    teachers = [db.create_user(f"t{i}@college.edu", f"Teacher {i}", "h") for i in range(8)]
    workers = [_service(db, tmp_path) for _ in range(3)]
    stop = threading.Event()
    submitted: list[str] = []
    sub_lock = threading.Lock()

    def teacher(n: int) -> None:
        for b in range(5):
            subs = [Submission(f"T{n}-B{b}-R{r}", student_name=f"Student {r}",
                               link=f"https://udemy-certificate-verify.in/{n}-{b}-{r}") for r in range(4)]
            job = workers[0].submit(teachers[n], "sheet", f"Batch {n}-{b}", subs, [])
            with sub_lock:
                submitted.append(job)

    def work(service: JobService) -> None:
        while not stop.is_set():
            if not service.run_pending():
                stop.wait(0.05)

    worker_threads = [threading.Thread(target=work, args=(w,)) for w in workers]
    for t in worker_threads:
        t.start()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(teacher, range(8)))
    for _ in range(600):  # up to 60 s
        if all(db.get_job(j)["status"] == DONE for j in submitted):
            break
        stop.wait(0.1)
    stop.set()
    for t in worker_threads:
        t.join(10)

    assert len(submitted) == 40
    assert all(db.get_job(j)["status"] == DONE and db.get_job(j)["done"] == 4 for j in submitted)
    assert len(count_checks) == 160 and set(count_checks.values()) == {1}
    # each teacher sees only their own 5 batches
    assert all(len(db.list_jobs(t)) == 5 for t in teachers)


def test_crashed_worker_is_taken_over(db, tmp_path, count_checks):
    """A worker that dies mid-batch: its lease expires and another worker finishes the
    remaining certificates; the dead worker can no longer mark the job finished."""
    service = _service(db, tmp_path)
    job = service.submit(None, "sheet", "t", [Submission(f"R{i}", link=f"https://x-verify.in/{i}")
                                              for i in range(6)], [])
    assert db.claim_job("dead-worker", lease_seconds=-1) == job  # claimed, then the process "died"
    # it had already checked two certificates before dying
    from certverify.engine import Context, verify

    for idx in (0, 1):
        done = json.dumps(verify(Submission(f"R{idx}", link=f"https://x-verify.in/{idx}"),
                                 Context(FakeFetcher(offline=True)), index=idx).to_dict())
        db.update_item(job, idx, state="checked", auto_status="REVIEW", result=done, base_result=done)
    assert service.run_pending()
    assert db.get_job(job)["status"] == DONE and db.get_job(job)["done"] == 6
    assert sorted(count_checks) == [f"R{i}" for i in range(2, 6)]  # finished work was not redone
    assert db.finish_job(job, "failed", worker_id="dead-worker") is False
    assert db.get_job(job)["status"] == DONE


def test_lease_is_renewed_while_a_long_batch_runs(db, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs_module, "HEARTBEAT_SECONDS", 0.05)
    service = _service(db, tmp_path)
    job = service.submit(None, "single", "t", [Submission("R0", link="https://x-verify.in/0")], [])
    seen: list[str] = []
    real = jobs_module.verify

    def slow(sub, ctx, index=0, artifacts=None):  # noqa: ANN001, ANN202
        first = db.get_job(job)["lease_until"]
        threading.Event().wait(0.3)
        seen.extend([first, db.get_job(job)["lease_until"]])
        assert db.get_job(job)["status"] == RUNNING
        return real(sub, ctx, index=index, artifacts=artifacts)

    monkeypatch.setattr(jobs_module, "verify", slow)
    drain(service)
    assert db.get_job(job)["status"] == DONE and seen and seen[1] >= seen[0]


def test_parallel_uploads_into_one_draft_get_distinct_numbers(db, tmp_path):
    service = _service(db, tmp_path)
    job = service.submit(None, "sheet", "draft", [], [], draft=True)

    def add(n: int) -> None:
        service.add_to_draft(job, [Submission(f"U{n}-{k}", file_name=f"c{n}{k}.jpg", file_bytes=f"{n}-{k}".encode())
                                   for k in range(3)], [f"upload {n}"])

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(add, range(6)))
    rows = db.all_items(job)
    assert [r["idx"] for r in rows] == list(range(18)) and db.get_job(job)["total"] == 18
    for r in rows:  # every item's stored file is the one that was uploaded with it
        n, k = r["source"][1:].split("-")
        assert service.storage.get(r["file_key"]) == f"{n}-{k}".encode()


def test_finalize_and_review_cannot_interleave(db, tmp_path):
    """Decisions and 'Check again' are refused once a batch is finalized, and running them
    at the same moment as Finalize never corrupts the batch."""
    service = _service(db, tmp_path)
    admin = db.create_user("hod@college.edu", "HOD", "h", role="admin")
    job = service.submit(admin, "sheet", "t", [Submission(f"R{i}", link=f"https://x-verify.in/{i}")
                                               for i in range(8)], [])
    drain(service)
    barrier = threading.Barrier(9)

    def review(i: int) -> bool:
        barrier.wait()
        return db.set_review(job, i, review_status="FAKE", review_note="checked by hand", reviewed_by=admin)

    def finalize() -> str:
        barrier.wait()
        return db.finalize_job(job, admin, allow_pending=True)[0]

    with ThreadPoolExecutor(9) as pool:
        reviews = [pool.submit(review, i) for i in range(8)]
        fin = pool.submit(finalize)
        assert fin.result() == "ok"
        saved = [f.result() for f in reviews]
    stored = [r["review_status"] for r in db.all_items(job)]
    assert stored == ["FAKE" if ok else None for ok in saved]  # each decision either fully saved or refused
    assert db.set_review(job, 0, review_status="GENUINE") is False
    assert db.mark_for_recheck(job, [0]) is False
    assert db.get_job(job)["phase"] == "finalized"


def test_settings_saved_by_two_admins_at_once(db):
    def save(i: int) -> None:
        db.set_settings({"institution_name": f"Name {i}", "department": "AIML"})

    with ThreadPoolExecutor(10) as pool:
        list(pool.map(save, range(40)))
    s = db.get_settings()
    assert s["institution_name"].startswith("Name ") and s["department"] == "AIML"


def test_a_failed_batch_creation_leaves_nothing_behind(db):
    job = new_job_id()
    with pytest.raises(IntegrityError):  # two items with the same number: the insert fails
        db.create_job(job, None, "sheet", "t", [], [{"source": "a"}, {"source": "b"}])
        db.create_job(job, None, "sheet", "t", [], [{"source": "a"}])
    assert db.get_job(job) is not None  # the first, valid batch exists
    other = new_job_id()
    from certverify.db import items, jobs

    with pytest.raises(IntegrityError), db.engine.begin() as c:
        c.execute(jobs.insert().values(id=other, created_at="x", kind="sheet", title="t", status="queued",
                                       total=2, notes="[]", error=""))
        c.execute(items.insert(), [{"job_id": other, "idx": 0, "source": "a"}, {"job_id": other, "idx": 0,
                                                                                 "source": "b"}])
    assert db.get_job(other) is None and db.all_items(other) == []  # rolled back as a whole
