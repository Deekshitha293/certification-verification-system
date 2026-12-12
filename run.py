"""Run the Certificate Verification System on this computer.

    python run.py                 start on http://localhost:8000 (this computer only)
    python run.py --lan           also allow other computers on the same network
    python run.py create-admin    create an administrator account from the console
    python run.py worker          run only the background worker (optional, advanced)
    python run.py purge           delete batches older than RETENTION_DAYS now

Works on Windows, macOS and Linux. Uses Waitress (a pure-Python web server),
so no extra software is needed besides Python and Tesseract OCR.
"""

from __future__ import annotations

import argparse
import getpass
import os
import socket
import sys

from certverify.config import load_dotenv


def lan_addresses() -> list[str]:
    addresses = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
            addresses.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in addresses if not a.startswith("127."))


def serve(args: argparse.Namespace) -> None:
    from waitress import serve as waitress_serve

    from certverify import create_app
    from certverify.extract import tesseract_available

    host = "0.0.0.0" if args.lan else args.host  # noqa: S104 - explicit opt-in for LAN access
    app = create_app()
    print("\n  Certificate Verification System")
    print(f"  Open:  http://localhost:{args.port}")
    if args.lan:
        for ip in lan_addresses():
            print(f"  Other computers on this network:  http://{ip}:{args.port}")
        print("  (Allow the port in the firewall if they cannot connect. Use only on a trusted network.)")
    if app.config.get("SETUP_TOKEN"):
        print(f"\n  FIRST RUN: create the administrator account here:\n"
              f"  http://localhost:{args.port}/setup?token={app.config['SETUP_TOKEN']}")
    if not tesseract_available():
        print("\n  WARNING: Tesseract OCR was not found. Certificate images cannot be read.")
        print("  Install it (see README) or set TESSERACT_CMD to tesseract's full path.")
    print(f"\n  Data folder: {app.config['DATA_DIR']}\n  Press Ctrl+C to stop.\n")
    waitress_serve(app, host=host, port=args.port, threads=args.threads, max_request_body_size=app.config[
        "MAX_CONTENT_LENGTH"] + 1024 * 1024, ident="certverify")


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
    from pathlib import Path

    (Path(app.config["DATA_DIR"]) / "setup_token.txt").unlink(missing_ok=True)
    print(f"Administrator {email} created. Start the app with: python run.py")


def worker(_: argparse.Namespace) -> None:
    from certverify import create_app
    from certverify.jobs import Worker

    app = create_app(start_worker=False)
    print("Background worker running. Press Ctrl+C to stop.")
    w = Worker(app.extensions["jobs"])
    w.run()


def purge(_: argparse.Namespace) -> None:
    from certverify import create_app

    app = create_app(start_worker=False)
    n = app.extensions["jobs"].purge_expired(app.config["RETENTION_DAYS"])
    print(f"Deleted {n} batch(es) older than {app.config['RETENTION_DAYS']} days.")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Certificate Verification System")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "create-admin", "worker", "purge"])
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--lan", action="store_true", help="listen on all network interfaces")
    parser.add_argument("--threads", type=int, default=8)
    args = parser.parse_args()
    {"serve": serve, "create-admin": create_admin, "worker": worker, "purge": purge}[args.command](args)


if __name__ == "__main__":
    main()
