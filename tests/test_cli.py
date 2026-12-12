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


def test_check_prepares_data_folder(tmp_path, monkeypatch, capsys):
    import pytest

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SECRET_KEY", "test")
    monkeypatch.setattr(sys, "argv", ["run.py", "check", "--port", "8799"])
    with pytest.raises(SystemExit) as exc:
        run.main()
    out = capsys.readouterr().out
    assert exc.value.code == 0, out
    assert "[OK] Python" in out and "Data folder and database ready" in out
    assert (tmp_path / "data" / "certverify.db").is_file()


def test_stop_when_not_running(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["run.py", "stop"])
    run.main()
    assert "not running" in capsys.readouterr().out
    (tmp_path / "server.pid").write_text('{"pid": 999999, "port": 8798}')
    run.main()  # stale pid file of a crashed run: cleaned up, nothing killed
    assert not (tmp_path / "server.pid").exists()


def test_windows_scripts_are_plain_ascii_with_crlf():
    from pathlib import Path

    for name in ("setup_windows.bat", "start.bat", "stop.bat", "start_lan.bat"):
        data = Path(name).read_bytes()
        assert data.isascii(), name
        assert b"\r\n" in data and data.count(b"\n") == data.count(b"\r\n"), name
