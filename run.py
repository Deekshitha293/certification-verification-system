"""Run the Certificate Verifier on this computer.

    python run.py                 start, and open the browser at http://127.0.0.1:8000
    python run.py --lan           also allow other computers on the same (trusted) network
    python run.py --no-browser    start without opening a browser
    python run.py stop            stop a running copy
    python run.py check           check the installation (Python packages, Tesseract, data folder)
    python run.py create-admin    create an administrator account from the console
    python run.py worker          run only the background worker (optional, advanced)
    python run.py setup-postgres  create the PostgreSQL database + app account, write .env
    python run.py migrate-db      copy the data from the built-in SQLite database to PostgreSQL

Windows users normally just double-click start.bat (or the desktop shortcut
"Start Certificate Verifier") and stop.bat. Works the same on macOS and Linux.
Uses Waitress, a pure-Python web server: nothing else besides Python and
Tesseract OCR is needed, and no administrator rights.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from certverify.config import load_dotenv

TESSERACT_HELP = "https://github.com/UB-Mannheim/tesseract/wiki"


def _console_safe() -> None:
    """Old Windows consoles cannot print every character: never crash on that."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")


def lan_addresses() -> list[str]:
    addresses = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
            addresses.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in addresses if not a.startswith("127."))


def _data_dir() -> Path:
    from certverify.config import build_config

    return Path(build_config()["DATA_DIR"])


def _pid_file() -> Path:
    return _data_dir() / "server.pid"


def _running_here(port: int) -> bool:
    """Is a Certificate Verifier already answering on this port?"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1.5) as resp:  # noqa: S310
            return json.loads(resp.read().decode()).get("app") == "certverify"
    except (OSError, ValueError):
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name != "nt":  # like the web server: ignore sockets of a just-stopped run (TIME_WAIT)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _open_browser_when_ready(url: str, port: int) -> None:
    def wait_and_open() -> None:
        for _ in range(60):
            if _running_here(port):
                webbrowser.open(url)
                return
            time.sleep(0.5)

    threading.Thread(target=wait_and_open, daemon=True).start()


def serve(args: argparse.Namespace) -> None:
    from waitress import serve as waitress_serve

    from certverify import create_app
    from certverify.extract import tesseract_available

    local = f"http://127.0.0.1:{args.port}"
    if _running_here(args.port):
        print(f"\n  Certificate Verifier is already running: {local}")
        if not args.no_browser:
            webbrowser.open(local)
        return
    if not _port_free(args.port):
        sys.exit(f"\n  Port {args.port} is used by another program. Start on another port, e.g.:\n"
                 f"    python run.py --port {args.port + 1}")

    host = "0.0.0.0" if args.lan else args.host  # noqa: S104 - explicit opt-in for LAN access
    app = create_app()
    open_url = local
    if app.config.get("SETUP_TOKEN"):
        open_url = f"{local}/setup?token={app.config['SETUP_TOKEN']}"

    pid_file = Path(app.config["DATA_DIR"]) / "server.pid"
    pid_file.write_text(json.dumps({"pid": os.getpid(), "port": args.port}), encoding="utf-8")

    print("\n  ==========================================================")
    print("   Certificate Verifier is running.  KEEP THIS WINDOW OPEN.")
    print("   Close this window (or run stop.bat) to stop it.")
    print("  ==========================================================")
    print(f"\n  Open in your browser:  {local}")
    if args.lan:
        addresses = lan_addresses()
        for ip in addresses:
            print(f"  Other computers on this network:  http://{ip}:{args.port}")
        if not addresses:
            print("  (No network address found: other computers cannot connect.)")
        print("\n  WARNING: LAN mode. Anyone on this network can open the sign-in page.")
        print("  Use it only on a trusted network (staff room / department), never on public Wi-Fi.")
        print("  The app is NOT exposed to the internet. Windows may ask to allow it through the firewall:")
        print("  allow 'Private networks' only.")
    if app.config.get("SETUP_TOKEN"):
        print(f"\n  FIRST RUN: create the administrator account here:\n  {open_url}")
    if not tesseract_available():
        print("\n  WARNING: Tesseract OCR was not found, so certificate images cannot be read.")
        print(f"  Install it from {TESSERACT_HELP} and start again.")
    print(f"\n  Data folder: {Path(app.config['DATA_DIR']).resolve()}\n")
    if not args.no_browser:
        _open_browser_when_ready(open_url, args.port)
    try:
        waitress_serve(app, host=host, port=args.port, threads=args.threads,
                       max_request_body_size=app.config["MAX_CONTENT_LENGTH"] + 1024 * 1024, ident="certverify")
    finally:
        with contextlib.suppress(OSError):
            if json.loads(pid_file.read_text(encoding="utf-8")).get("pid") == os.getpid():
                pid_file.unlink()


def stop(_: argparse.Namespace) -> None:
    pid_file = _pid_file()
    if not pid_file.is_file():
        print("Certificate Verifier is not running (no server.pid file).")
        return
    try:
        info = json.loads(pid_file.read_text(encoding="utf-8"))
        pid, port = int(info["pid"]), int(info.get("port", 8000))
    except (OSError, ValueError, KeyError):
        pid_file.unlink(missing_ok=True)
        print("Removed an unreadable server.pid file. If the app is still open, close its window.")
        return
    if not _running_here(port):
        pid_file.unlink(missing_ok=True)
        print("Certificate Verifier was not running.")
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        if not _running_here(port):
            break
        time.sleep(0.5)
    pid_file.unlink(missing_ok=True)
    print("Certificate Verifier stopped." if not _running_here(port)
          else "Could not stop it automatically: close its window instead.")


def check(args: argparse.Namespace) -> None:
    """Installation check, used by setup_windows.bat. Exit code 1 only for blocking problems."""
    problems = 0
    ok = sys.version_info >= (3, 12)
    print(f"[{'OK' if ok else 'PROBLEM'}] Python {sys.version.split()[0]}"
          + ("" if ok else " (version 3.12 or newer is needed)"))
    problems += not ok
    for module in ("flask", "flask_wtf", "sqlalchemy", "waitress", "requests", "pypdf", "pypdfium2", "PIL",
                   "numpy", "cv2", "openpyxl", "reportlab", "rapidfuzz", "psycopg"):
        try:
            __import__(module)
        except ImportError:
            print(f"[PROBLEM] Python package '{module}' is missing. Run setup again.")
            problems += 1
    if not problems:
        print("[OK] Python packages installed")

    from certverify.extract import tesseract_cmd, tesseract_version

    cmd = tesseract_cmd()
    if cmd:
        print(f"[OK] Tesseract OCR: {tesseract_version() or 'found'} ({cmd})")
    else:
        print("[WARNING] Tesseract OCR was not found. Certificate pictures cannot be read until it is installed.")
        print(f"          Download (free): {TESSERACT_HELP}")
        print("          Install it with the default options, then run setup again.")

    try:
        from certverify import create_app

        app = create_app(start_worker=False)
        data_dir = Path(app.config["DATA_DIR"]).resolve()
        probe = data_dir / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        Path(app.config["STORAGE_DIR"]).mkdir(parents=True, exist_ok=True)
        db = app.extensions["db"]
        users = db.count_users()
        kind = "PostgreSQL" if db.is_postgres else "SQLite (built-in)"
        print(f"[OK] Database: {kind} - {db.safe_url}")
        print(f"[OK] Data folder and database ready: {data_dir}")
        print(f"[OK] {users} account(s)" if users else "[OK] No accounts yet: the first start opens the setup page.")
    except Exception as exc:  # report, do not crash the setup script
        from certverify.db import safe_url

        print(f"[PROBLEM] Could not prepare the data folder / database: {str(exc).splitlines()[0][:300]}")
        url = os.environ.get("DATABASE_URL", "")
        if url:
            print(f"          DATABASE_URL in .env: {safe_url(url)}")
            print("          Is the PostgreSQL service running (Windows: Services > postgresql-x64-16)?")
            print("          Are the host, port, database name and password in .env correct?")
        problems += 1

    if _running_here(args.port):
        print(f"[OK] The app is already running at http://127.0.0.1:{args.port}")
    elif not _port_free(args.port):
        print(f"[WARNING] Port {args.port} is used by another program. Start with: python run.py --port "
              f"{args.port + 1}")
    print("\nAll good." if not problems else f"\n{problems} problem(s) found.")
    sys.exit(1 if problems else 0)


def create_admin(_: argparse.Namespace) -> None:
    from certverify import create_app
    from certverify.auth import password_problem

    app = create_app(start_worker=False)
    db = app.extensions["db"]
    with app.app_context():
        name = input("Name: ").strip()
        email = input("E-mail: ").strip().lower()
        if db.get_user_by_email(email):
            sys.exit("An account with this e-mail already exists.")
        password = getpass.getpass("Password: ")
        if problem := password_problem(password, email):
            sys.exit(problem)
        if password != getpass.getpass("Repeat password: "):
            sys.exit("The passwords do not match.")
        from werkzeug.security import generate_password_hash

        db.create_user(email, name or email, generate_password_hash(password), role="admin")
        db.audit(None, "admin_created_cli", email)
    (Path(app.config["DATA_DIR"]) / "setup_token.txt").unlink(missing_ok=True)
    print(f"Administrator {email} created. Start the app with: python run.py")


def _set_env_value(key: str, value: str, path: Path = Path(".env")) -> None:
    """Write KEY=value into .env (replacing an existing line). .env is in .gitignore."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    lines = [ln for ln in lines if not ln.strip().startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):  # Windows has no chmod
        path.chmod(0o600)


def setup_postgres(args: argparse.Namespace) -> None:
    """Create the database and a limited app account in a local PostgreSQL, then save
    DATABASE_URL in .env. Uses the PostgreSQL superuser password once; it is not stored."""
    import secrets
    from urllib.parse import quote

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import URL

    print("PostgreSQL set-up for Certificate Verifier (press Enter to accept the value in brackets)")
    host = input("PostgreSQL host [127.0.0.1]: ").strip() or "127.0.0.1"
    port = int(input("PostgreSQL port [5432]: ").strip() or "5432")
    superuser = input("Administrator user name [postgres]: ").strip() or "postgres"
    su_password = getpass.getpass(f"Password of '{superuser}' (chosen when PostgreSQL was installed): ")
    db_name = input("Database name to create [certverify]: ").strip() or "certverify"
    app_user = input("App account to create [certverify_app]: ").strip() or "certverify_app"
    for value in (db_name, app_user):
        if not value.replace("_", "").isalnum() or not value[0].isalpha():
            sys.exit(f"'{value}' is not allowed: use letters, digits and _ only, starting with a letter.")
    app_password = secrets.token_urlsafe(24)

    admin = create_engine(URL.create("postgresql+psycopg", username=superuser, password=su_password, host=host,
                                     port=port, database="postgres"), isolation_level="AUTOCOMMIT",
                          connect_args={"connect_timeout": 10})
    try:
        with admin.connect() as c:
            if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": app_user}).first():
                # token_urlsafe gives only A-Z a-z 0-9 - _, so it is safe inside quotes
                c.execute(text(f'ALTER ROLE "{app_user}" WITH LOGIN PASSWORD \'{app_password}\''))
                print(f"[OK] App account '{app_user}' existed: password renewed")
            else:
                c.execute(text(f'CREATE ROLE "{app_user}" WITH LOGIN PASSWORD \'{app_password}\''))
                print(f"[OK] App account '{app_user}' created (not a superuser)")
            if c.execute(text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": db_name}).first():
                print(f"[OK] Database '{db_name}' already exists: kept as it is")
            else:
                # C collation: text sorts byte by byte, exactly like SQLite did.
                c.execute(text(f'CREATE DATABASE "{db_name}" OWNER "{app_user}" ENCODING \'UTF8\' '
                               "LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0"))
                print(f"[OK] Database '{db_name}' created")
            c.execute(text(f'REVOKE ALL ON DATABASE "{db_name}" FROM PUBLIC'))
            c.execute(text(f'GRANT CONNECT, TEMPORARY ON DATABASE "{db_name}" TO "{app_user}"'))
    except Exception as exc:  # noqa: BLE001 - explain, do not show a traceback
        sys.exit(f"[PROBLEM] Could not set up PostgreSQL: {str(exc).splitlines()[0][:300]}\n"
                 "          Check that PostgreSQL is installed and running, and the password is right.")
    finally:
        admin.dispose()

    url = f"postgresql+psycopg://{app_user}:{quote(app_password, safe='')}@{host}:{port}/{db_name}"
    _set_env_value("DATABASE_URL", url)
    os.environ["DATABASE_URL"] = url
    from certverify.db import Database

    Database(url).engine.dispose()  # creates the tables as the app account: proves the account works
    print("[OK] Tables created. DATABASE_URL saved in .env (this file is never uploaded to GitHub).")
    print("\nNext: if you already used the app with the built-in database, copy that data now:")
    print("    python run.py migrate-db      (or double-click migrate_to_postgres.bat)")


def migrate_db(args: argparse.Namespace) -> None:
    from certverify.config import build_config
    from certverify.migrate import MigrationError, migrate

    cfg = build_config({"SECRET_KEY": "not-needed-for-migration"})
    default_sqlite = f"sqlite:///{(Path(cfg['DATA_DIR']) / 'certverify.db').as_posix()}"
    source = args.source or default_sqlite
    target = args.target or os.environ.get("DATABASE_URL", "")
    if not target or target.startswith("sqlite") and not args.target:
        sys.exit("[PROBLEM] No PostgreSQL database configured. Run 'python run.py setup-postgres' first, "
                 "or pass --target postgresql+psycopg://user:password@host/db")
    if _running_here(args.port):
        sys.exit("[PROBLEM] The app is running. Stop it first (stop.bat), so no new data arrives while copying.")
    print("Copying all data. The original database is backed up first and is not changed.\n")
    try:
        report = migrate(source, target, cfg["DATA_DIR"])
    except MigrationError as exc:
        sys.exit(f"\n[PROBLEM] Migration stopped, nothing was changed in the target: {exc}")
    print(f"\nMigration complete and verified. Report: {report['report_file']}")
    for w in report.get("warnings", []):
        print(f"[WARNING] {w}")
    print("The app now uses PostgreSQL (DATABASE_URL in .env). Start it as usual.")
    print("To go back to the old database at any time: put # in front of DATABASE_URL in .env and restart.")


def worker(_: argparse.Namespace) -> None:
    from certverify import create_app
    from certverify.jobs import Worker

    app = create_app(start_worker=False)
    print("Background worker running. Press Ctrl+C to stop.")
    Worker(app.extensions["jobs"]).run()


def main() -> None:
    _console_safe()
    load_dotenv()
    parser = argparse.ArgumentParser(description="Certificate Verifier")
    parser.add_argument("command", nargs="?", default="serve",
                        choices=["serve", "stop", "check", "create-admin", "worker", "setup-postgres",
                                 "migrate-db"])
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--lan", action="store_true", help="listen on all network interfaces (trusted networks only)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--source", help="migrate-db: database to copy from (default: the built-in SQLite file)")
    parser.add_argument("--target", help="migrate-db: database to copy into (default: DATABASE_URL)")
    args = parser.parse_args()
    {"serve": serve, "stop": stop, "check": check, "create-admin": create_admin, "worker": worker,
     "setup-postgres": setup_postgres, "migrate-db": migrate_db}[args.command](args)


if __name__ == "__main__":
    main()
