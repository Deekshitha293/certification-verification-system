import pytest

from certverify.db import Database
from certverify.jobs import JobService, drain
from certverify.models import Submission
from certverify.storage import LocalStorage, StorageError, make_key
from tests.conftest import OWNER_ID, udemy_certificate


def test_storage_rejects_path_traversal(tmp_path):
    s = LocalStorage(str(tmp_path))
    with pytest.raises(StorageError):
        s.put("../../etc/passwd", b"x")
    with pytest.raises(StorageError):
        s.get("a" * 32 + "/../../x.pdf")
    key = make_key("a" * 32, 3, "My Cert.PDF")
    assert key == "a" * 32 + "/3.pdf"
    s.put(key, b"data")
    assert s.get(key) == b"data"
    s.delete_prefix("a" * 32)
    assert not s.exists(key)


@pytest.fixture
def service(tmp_path, official_fetcher):
    db = Database(f"sqlite:///{tmp_path / 't.db'}")
    return JobService(db, LocalStorage(str(tmp_path / "files")), official_fetcher, worker_threads=2)


def test_queue_survives_restart(tmp_path, service, official_fetcher):
    job = service.submit(None, "sheet", "t", [Submission("Row 2", student_name="Priya Sharma",
                                                         link=f"https://ude.my/{OWNER_ID}")], [])
    # simulate a crash: a worker claimed the job, then the process died
    assert service.db.claim_job("dead-worker", lease_seconds=-1) == job
    restarted = JobService(Database(f"sqlite:///{tmp_path / 't.db'}"), service.storage, official_fetcher)
    drain(restarted)  # expired lease -> picked up again
    item = restarted.db.all_items(job)[0]
    assert item["state"] == "checked" and item["auto_status"] == "GENUINE"
    assert restarted.db.get_job(job)["status"] == "done"


def test_files_can_be_deleted_after_checking(tmp_path, official_fetcher):
    db = Database(f"sqlite:///{tmp_path / 't.db'}")
    service = JobService(db, LocalStorage(str(tmp_path / "files")), official_fetcher, keep_files=False)
    job = service.submit(None, "files", "t", [Submission("c.jpg", file_name="c.jpg",
                                                         file_bytes=udemy_certificate())], [])
    drain(service)
    assert db.all_items(job)[0]["file_key"] is None
    assert not (tmp_path / "files" / job).exists()


def test_duplicate_checks_are_recomputed_not_accumulated(service):
    subs = [Submission("Row 2", student_name="Priya Sharma", link=f"https://ude.my/{OWNER_ID}"),
            Submission("Row 3", student_name="Kiran Rao", link=f"https://ude.my/{OWNER_ID}")]
    job = service.submit(None, "sheet", "t", subs, [])
    drain(service)
    service.recheck(job)
    drain(service)
    import json

    findings = json.loads(service.db.all_items(job)[0]["result"])["findings"]
    assert sum(1 for f in findings if f["code"] == "DUPLICATE") == 1
