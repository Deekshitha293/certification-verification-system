"""Staff accounts: local, free, stored in the app's own database.

* Passwords hashed with Werkzeug's scrypt (salted, slow by design).
* Sessions are signed cookies carrying the user id and a session version;
  changing a password or deactivating a user logs out all their sessions.
* Accounts lock for LOCKOUT_MINUTES after MAX_FAILED_LOGINS wrong passwords,
  and each IP address is throttled.
* The first administrator is created with a one-time setup link (printed in
  the server console) or with `python run.py create-admin`.

Google Workspace / Microsoft sign-in can be added later as an optional login
provider that maps an e-mail to a row in `users`; it is not needed to run.
"""

from __future__ import annotations

import contextlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import Database, now

bp = Blueprint("auth", __name__)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DUMMY_HASH = generate_password_hash("not-a-real-password")
_ip_failures: dict[str, deque] = defaultdict(deque)
IP_FAILURE_LIMIT = 20
IP_WINDOW_SECONDS = 15 * 60
PUBLIC_ENDPOINTS = {"auth.login", "auth.setup", "main.healthz", "static", "admin.logo"}


def db() -> Database:
    return current_app.extensions["db"]


def client_ip() -> str:
    return request.remote_addr or ""


def audit(action: str, detail: str = "") -> None:
    db().audit(getattr(g, "user", None), action, detail, client_ip())


# ------------------------------------------------------------------ passwords

def password_problem(password: str, email: str = "") -> str | None:
    min_len = current_app.config["MIN_PASSWORD_LENGTH"]
    if len(password) < min_len:
        return f"Use at least {min_len} characters."
    if len(password) > 200:
        return "That password is too long."
    if email and password.lower() == email.lower():
        return "The password must not be your e-mail address."
    if len(set(password)) < 4:
        return "That password is too simple."
    return None


def hash_password(password: str) -> str:
    return generate_password_hash(password)


# ------------------------------------------------------------------ setup token

def setup_token_path() -> Path:
    return Path(current_app.config["DATA_DIR"]) / "setup_token.txt"


def ensure_setup_token(data_dir: str) -> str:
    """One-time token for creating the first admin; shared by all processes via a file."""
    path = Path(data_dir) / "setup_token.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    token = secrets.token_urlsafe(24)
    path.write_text(token, encoding="utf-8")
    with contextlib.suppress(OSError):
        path.chmod(0o600)
    return token


# ------------------------------------------------------------------ session handling

@bp.before_app_request
def load_user() -> Any:
    g.user = None
    uid = session.get("uid")
    if uid:
        user = db().get_user(uid)
        if user and user["is_active"] and user["session_version"] == session.get("sv"):
            g.user = user
        else:
            session.clear()
    if g.user is None and request.endpoint not in PUBLIC_ENDPOINTS:
        if db().count_users() == 0:
            return redirect(url_for("auth.setup"))
        if request.path.startswith("/api/"):
            abort(401)
        nxt = request.full_path if request.method == "GET" else ""
        return redirect(url_for("auth.login", next=nxt.rstrip("?") or None))
    return None


def admin_required(view):  # noqa: ANN001, ANN201
    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not g.user or g.user["role"] != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def _start_session(user: dict) -> None:
    session.clear()
    session["uid"] = user["id"]
    session["sv"] = user["session_version"]
    session.permanent = True


def _safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("main.index")


def _ip_blocked(ip: str) -> bool:
    q = _ip_failures[ip]
    cutoff = time.monotonic() - IP_WINDOW_SECONDS
    while q and q[0] < cutoff:
        q.popleft()
    return len(q) >= IP_FAILURE_LIMIT


# ------------------------------------------------------------------ routes

@bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    if db().count_users() == 0:
        return redirect(url_for("auth.setup"))
    if request.method == "POST":
        ip = client_ip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if _ip_blocked(ip):
            flash("Too many failed sign-in attempts from this computer. Try again in 15 minutes.", "error")
            return render_template("login.html", email=email), 429
        user = db().get_user_by_email(email) if email else None
        locked = bool(user and user["locked_until"] and user["locked_until"] > now())
        ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
        if user and ok and user["is_active"] and not locked:
            db().update_user(user["id"], failed_logins=0, locked_until=None, last_login_at=now())
            _start_session(user)
            g.user = user
            audit("login")
            return redirect(_safe_next(request.args.get("next")))
        _ip_failures[ip].append(time.monotonic())
        if user and not locked:
            fails = user["failed_logins"] + 1
            values: dict[str, Any] = {"failed_logins": fails}
            if fails >= current_app.config["MAX_FAILED_LOGINS"]:
                until = datetime.now(UTC) + timedelta(minutes=current_app.config["LOCKOUT_MINUTES"])
                values.update(locked_until=until.isoformat(timespec="seconds"), failed_logins=0)
            db().update_user(user["id"], **values)
        db().audit(None, "login_failed", email, ip)
        if locked:
            flash("This account is temporarily locked after several wrong passwords. Try again later.", "error")
        else:
            flash("Wrong e-mail or password.", "error")
        return render_template("login.html", email=email), 401
    return render_template("login.html", email="")


@bp.route("/logout", methods=["POST"])
def logout() -> Any:
    if g.user:
        audit("logout")
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/setup", methods=["GET", "POST"])
def setup() -> Any:
    """Create the first administrator. Needs the one-time token from the server console."""
    if db().count_users() > 0:
        return redirect(url_for("auth.login"))
    expected = ensure_setup_token(current_app.config["DATA_DIR"])
    token = request.values.get("token", "")
    valid = bool(token) and hmac.compare_digest(token, expected)
    if request.method == "POST" and valid:
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        problem = (None if name else "Enter your name.") or \
            (None if _EMAIL.match(email) else "Enter a valid e-mail address.") or \
            password_problem(password, email) or \
            (None if password == request.form.get("password2") else "The passwords do not match.")
        if problem:
            flash(problem, "error")
        else:
            uid = db().create_user(email, name, hash_password(password), role="admin")
            setup_token_path().unlink(missing_ok=True)
            user = db().get_user(uid)
            _start_session(user)
            g.user = user
            audit("setup_admin", email)
            flash("Administrator account created. Now tell us about your institution.", "message")
            return redirect(url_for("admin.welcome"))
    return render_template("setup.html", token=token, valid=valid)


@bp.route("/account", methods=["GET", "POST"])
def account() -> Any:
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        if not check_password_hash(g.user["password_hash"], current):
            flash("Your current password is wrong.", "error")
        elif problem := password_problem(new, g.user["email"]):
            flash(problem, "error")
        elif new != request.form.get("new_password2"):
            flash("The new passwords do not match.", "error")
        else:
            version = g.user["session_version"] + 1
            db().update_user(g.user["id"], password_hash=hash_password(new), session_version=version)
            g.user = db().get_user(g.user["id"])
            _start_session(g.user)
            audit("password_changed")
            flash("Password changed. Other sessions have been signed out.", "message")
            return redirect(url_for("auth.account"))
    return render_template("account.html")


@bp.route("/staff", methods=["GET", "POST"])
@admin_required
def staff() -> Any:
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = "admin" if request.form.get("role") == "admin" else "staff"
        password = request.form.get("password", "")
        problem = (None if name else "Enter a name.") or \
            (None if _EMAIL.match(email) else "Enter a valid e-mail address.") or \
            (None if not db().get_user_by_email(email) else "An account with this e-mail already exists.") or \
            password_problem(password, email)
        if problem:
            flash(problem, "error")
        else:
            db().create_user(email, name, hash_password(password), role)
            audit("user_created", f"{email} ({role})")
            flash(f"Account created for {name}. Give them the password privately; they can change it "
                  "under My account.", "message")
            return redirect(url_for("auth.staff"))
    return render_template("staff.html", users=db().list_users())


@bp.route("/staff/<int:user_id>", methods=["POST"])
@admin_required
def staff_update(user_id: int) -> Any:
    user = db().get_user(user_id)
    if not user:
        abort(404)
    action = request.form.get("action")
    is_last_admin = user["role"] == "admin" and user["is_active"] and db().count_active_admins() <= 1
    if action in ("deactivate", "make_staff") and is_last_admin:
        flash("You cannot remove the last active administrator.", "error")
    elif action == "deactivate":
        db().update_user(user_id, is_active=False, session_version=user["session_version"] + 1)
        audit("user_deactivated", user["email"])
    elif action == "activate":
        db().update_user(user_id, is_active=True, failed_logins=0, locked_until=None)
        audit("user_activated", user["email"])
    elif action in ("make_admin", "make_staff"):
        db().update_user(user_id, role="admin" if action == "make_admin" else "staff")
        audit("user_role_changed", f"{user['email']} -> {action}")
    elif action == "reset_password":
        password = request.form.get("password", "")
        if problem := password_problem(password, user["email"]):
            flash(problem, "error")
        else:
            db().update_user(user_id, password_hash=hash_password(password), failed_logins=0, locked_until=None,
                             session_version=user["session_version"] + 1)
            audit("user_password_reset", user["email"])
            flash(f"Password reset for {user['name']}.", "message")
    elif action == "unlock":
        db().update_user(user_id, failed_logins=0, locked_until=None)
        audit("user_unlocked", user["email"])
    return redirect(url_for("auth.staff"))


@bp.route("/audit")
@admin_required
def audit_page() -> Any:
    return render_template("audit.html", entries=db().list_audit())
