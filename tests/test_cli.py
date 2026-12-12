import sys

import run


def test_create_admin_from_console(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "test")
    answers = iter(["Head Teacher", "head@college.edu"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda _: "a-long-admin-password")
    monkeypatch.setattr(sys, "argv", ["run.py", "create-admin"])
    run.main()
    assert "created" in capsys.readouterr().out
    from certverify.db import Database

    user = Database(f"sqlite:///{tmp_path / 'certverify.db'}").get_user_by_email("head@college.edu")
    assert user["role"] == "admin"
    assert not (tmp_path / "setup_token.txt").exists()
