import pytest
from werkzeug.security import generate_password_hash

from certverify import create_app

PASSWORD = "correct-horse-battery"


@pytest.fixture
def app(tmp_path):
    return create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "DATA_DIR": str(tmp_path),
                       "SECRET_KEY": "test"}, start_worker=False)


def test_first_run_requires_setup_token(app, tmp_path):
    c = app.test_client()
    assert c.get("/").headers["Location"].endswith("/setup")
    form = {"name": "Admin", "email": "admin@college.edu", "password": PASSWORD, "password2": PASSWORD}
    c.post("/setup", data={**form, "token": "wrong"})
    assert app.extensions["db"].count_users() == 0
    token = (tmp_path / "setup_token.txt").read_text()
    assert c.post("/setup", data={**form, "token": token}).status_code == 302
    user = app.extensions["db"].get_user_by_email("admin@college.edu")
    assert user["role"] == "admin" and user["password_hash"] != PASSWORD
    assert not (tmp_path / "setup_token.txt").exists()
    assert c.get("/").status_code == 200
    assert c.get("/setup").status_code == 302  # setup is closed once an account exists


def test_login_required_everywhere(app):
    app.extensions["db"].create_user("a@college.edu", "A", generate_password_hash(PASSWORD), "admin")
    c = app.test_client()
    assert "/login" in c.get("/history").headers["Location"]
    assert c.get("/api/jobs/" + "0" * 32).status_code == 401
    assert c.get("/healthz").status_code == 200


def test_lockout_after_repeated_failures(app):
    db = app.extensions["db"]
    db.create_user("a@college.edu", "A", generate_password_hash(PASSWORD), "admin")
    c = app.test_client()
    for _ in range(app.config["MAX_FAILED_LOGINS"]):
        assert c.post("/login", data={"email": "a@college.edu", "password": "wrong-password"}).status_code == 401
    # even the right password is refused while locked
    assert c.post("/login", data={"email": "a@college.edu", "password": PASSWORD}).status_code == 401
    assert db.get_user_by_email("a@college.edu")["locked_until"]


def test_password_change_signs_out_other_sessions(app):
    app.extensions["db"].create_user("a@college.edu", "A", generate_password_hash(PASSWORD), "staff")
    first, second = app.test_client(), app.test_client()
    for c in (first, second):
        c.post("/login", data={"email": "a@college.edu", "password": PASSWORD})
    new = "another-long-password"
    first.post("/account", data={"current_password": PASSWORD, "new_password": new, "new_password2": new})
    assert first.get("/").status_code == 200
    assert second.get("/").status_code == 302


def test_staff_management_is_admin_only(app):
    db = app.extensions["db"]
    db.create_user("admin@college.edu", "Admin", generate_password_hash(PASSWORD), "admin")
    db.create_user("staff@college.edu", "Staff", generate_password_hash(PASSWORD), "staff")
    staff = app.test_client()
    staff.post("/login", data={"email": "staff@college.edu", "password": PASSWORD})
    assert staff.get("/staff").status_code == 403
    assert staff.get("/audit").status_code == 403

    admin = app.test_client()
    admin.post("/login", data={"email": "admin@college.edu", "password": PASSWORD})
    admin.post("/staff", data={"name": "New", "email": "new@college.edu", "password": "short", "role": "staff"})
    assert db.get_user_by_email("new@college.edu") is None  # weak password rejected
    admin.post("/staff", data={"name": "New", "email": "new@college.edu", "password": PASSWORD, "role": "staff"})
    new = db.get_user_by_email("new@college.edu")
    admin.post(f"/staff/{new['id']}", data={"action": "deactivate"})
    c = app.test_client()
    assert c.post("/login", data={"email": "new@college.edu", "password": PASSWORD}).status_code == 401
    # the last administrator cannot be removed
    me = db.get_user_by_email("admin@college.edu")
    admin.post(f"/staff/{me['id']}", data={"action": "make_staff"})
    assert db.get_user(me["id"])["role"] == "admin"
    assert b"user_created" in admin.get("/audit").data


def test_open_redirect_blocked(app):
    app.extensions["db"].create_user("a@college.edu", "A", generate_password_hash(PASSWORD), "staff")
    r = app.test_client().post("/login?next=//evil.example", data={"email": "a@college.edu", "password": PASSWORD})
    assert r.headers["Location"] == "/"
