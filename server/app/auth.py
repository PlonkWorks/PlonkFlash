"""
Logging in: passwords, the session cookie, CSRF, and slowing down password guessers.

    password      argon2id (argon2-cffi's defaults, RFC 9106's "low memory" profile)
    session       a random token in the cookie __Host-session; the database keeps only its sha256,
                  so a copy of the database can't be used to log in
    two stages    an account with TOTP gets a session that is only "half logged in" until the
                  code is entered (totp_passed = 0): it can reach /login/totp and /logout, nothing else
    CSRF          every form carries the session's csrf_token, checked on every POST
    guessing      too many failed logins from one IP address (or for one name) are refused for a
                  while, and each failure goes to data/logs/auth.log, which fail2ban on grendle
                  watches and bans repeat offenders from

The cookie: __Host-session, HttpOnly, Secure, SameSite=Lax, Path=/, no Domain. The __Host- prefix
pins it to flash.plonklab.com exactly, which matters because adventure.plonklab.com counts as the
same SITE to a browser (PLAN.md section 8).
"""
import collections
import datetime
import hashlib
import hmac
import re
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app import db

COOKIE = "__Host-session"
SESSION_DAYS = 14
PASSWORD_MIN, PASSWORD_MAX = 12, 256          # long beats complicated (NIST SP 800-63B)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")    # account names: "merry", "aaron"
NO_PASSWORD = "!"                             # users.password_hash while a reset link is open

# Guessing limits: within any WINDOW, this many failures, and the next try is refused.
THROTTLE_WINDOW_SECONDS = 15 * 60
THROTTLE_PER_IP = 10
THROTTLE_PER_NAME = 20      # higher, so a stranger can't easily lock a real person out

_hasher = PasswordHasher()
# Checked against when the name doesn't exist, so a wrong name takes as long as a wrong password
# (otherwise the timing would tell a guesser which names are real).
_DUMMY_HASH = _hasher.hash("not a real password, only here to spend the same time")


# --- passwords -----------------------------------------------------------------------------------
def password_problem(password: str) -> str | None:
    """Why a new password can't be used, or None if it's fine."""
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters. A few random words is easy to type and strong."
    if len(password) > PASSWORD_MAX:
        return f"Use at most {PASSWORD_MAX} characters."
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def password_matches(stored_hash: str | None, password: str) -> bool:
    """Always spends the same time, whether or not the account exists or has a password."""
    usable = stored_hash not in (None, NO_PASSWORD)
    try:
        return _hasher.verify(stored_hash if usable else _DUMMY_HASH, password) and usable
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# --- tokens and time -------------------------------------------------------------------------------
def new_token() -> str:
    """256 random bits, URL-safe: for session cookies, invite links and CSRF tokens."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def utc_in(**delta) -> str:
    """A time from now, in the database's format (db.now()): e.g. utc_in(days=14)."""
    when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(**delta)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- sessions --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Session:
    """Who this browser is logged in as. `user` is the users row."""
    token_hash: str
    csrf_token: str
    totp_passed: bool
    totp_pending: str | None
    user: object

    @property
    def needs_totp(self) -> bool:
        """Logged in with the password, but the TOTP code is still to come."""
        return bool(self.user["totp_secret"]) and not self.totp_passed

    @property
    def is_admin(self) -> bool:
        """Admin powers need TOTP: an admin account without it set up is treated as a friend's
        account until it is (the /account page asks for it)."""
        return bool(self.user["is_admin"]) and bool(self.user["totp_secret"]) and self.totp_passed


def start_session(conn, user_id: int) -> str:
    """Log a browser in as this user, and return the cookie's token. Always a NEW token (so a
    token planted before login is worthless). Expired sessions are cleared on the way."""
    conn.execute("DELETE FROM sessions WHERE expires < ?", (db.now(),))
    token = new_token()
    has_totp = conn.execute("SELECT totp_secret IS NOT NULL FROM users WHERE id = ?", (user_id,)).fetchone()[0]
    conn.execute("INSERT INTO sessions (token_hash, user_id, csrf_token, totp_passed, created, expires) "
                 "VALUES (?, ?, ?, ?, ?, ?)",
                 (token_hash(token), user_id, new_token(), 0 if has_totp else 1, db.now(), utc_in(days=SESSION_DAYS)))
    return token


def session_from_cookie(conn, cookie: str | None) -> Session | None:
    """The browser's session, if the cookie is real, not expired, and the account is enabled."""
    if not cookie:
        return None
    row = conn.execute(
        """SELECT s.token_hash, s.csrf_token, s.totp_passed, s.totp_pending, s.expires, s.user_id
             FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND u.disabled = 0""", (token_hash(cookie),)).fetchone()
    if row is None or row["expires"] < db.now():
        return None
    user = conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    return Session(row["token_hash"], row["csrf_token"], bool(row["totp_passed"]), row["totp_pending"], user)


def end_session(conn, session: Session) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (session.token_hash,))


def end_all_sessions(conn, user_id: int, except_token_hash: str | None = None) -> None:
    """After a password change or a reset: every other browser logged in as this user is logged out."""
    conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash IS NOT ?", (user_id, except_token_hash))


def set_session_cookie(response, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, path="/",
                        secure=True, httponly=True, samesite="lax")


def clear_session_cookie(response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")


def csrf_ok(session: Session | None, sent: str | None) -> bool:
    return session is not None and bool(sent) and hmac.compare_digest(session.csrf_token, sent)


# What a "next" address may contain: a path on this site, and the characters a URL path or
# query uses. Nothing else, so no tab, newline, space, control character or backslash: browsers
# DELETE tabs and newlines from a URL, so "/<tab>/evil.example" would become "//evil.example",
# another site; and many read "\\" as "/". The first character after the "/" may not be another
# "/" or "\\" (that would also be another site).
NEXT_RE = re.compile(r"/(?![/\\])[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*")


def safe_next(path: str | None, fallback: str = "/") -> str:
    """Where to go after logging in: only ever a path on THIS site, otherwise `fallback`.

        "/p/secret?a=1"                                      yes
        "//evil.example", "https://evil.example",
        "/\\evil.example", "/<tab>/evil.example"              no: each one is another site

    Two independent checks: the allowlist above, then the standard library must agree there's
    no scheme and no host in it. This one fills in forms (the hidden "next" field); the actual
    redirect, account_pages.go_next, repeats the same check inline."""
    if not path or not NEXT_RE.fullmatch(path):
        return fallback
    parts = urllib.parse.urlsplit(path)
    if parts.scheme or parts.netloc:
        return fallback
    return path


# --- guessing: throttle + the log fail2ban reads ------------------------------------------------------
class LoginThrottle:
    """Remembers recent failures per IP address and per account name (in memory: one process)."""

    def __init__(self, window=THROTTLE_WINDOW_SECONDS, per_ip=THROTTLE_PER_IP, per_name=THROTTLE_PER_NAME):
        self.window, self.limits = window, {"ip": per_ip, "name": per_name}
        self._failures = {}            # ("ip", "1.2.3.4") -> deque of failure times, oldest first
        self._lock = threading.Lock()

    @staticmethod
    def _keys(ip, name):
        # Names are cut to 64 characters: a key never grows with what a stranger types.
        return (("ip", ip), ("name", name.lower()[:64]))

    def _count(self, key, now) -> int:
        """Failures for this key inside the window. Old ones are dropped, and a key with none left
        is forgotten, so the memory used only grows with RECENT failures."""
        times = self._failures.get(key)
        while times and times[0] <= now - self.window:
            times.popleft()
        if not times:
            self._failures.pop(key, None)
            return 0
        return len(times)

    def blocked(self, ip: str, name: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(self._count(key, now) >= self.limits[key[0]] for key in self._keys(ip, name))

    def failed(self, ip: str, name: str) -> None:
        now = time.monotonic()
        with self._lock:
            for key in self._keys(ip, name):
                self._count(key, now)
                self._failures.setdefault(key, collections.deque()).append(now)


class AuthLog:
    """One line per login event, for people and for fail2ban:

        2026-11-30T15:04:05Z login-failed ip=203.0.113.9 name=merry

    Names are logged only if they look like account names (anything else becomes "?"), so a
    crafted name can't forge a log line. The file rolls over to auth.log.1 at 1 MB.
    """
    MAX_BYTES = 1024 * 1024

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        # Made at start, empty: fail2ban's jail watches this file, and won't start on a missing one.
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)

    def write(self, event: str, ip: str, name: str = "") -> None:
        name = name.lower() if NAME_RE.fullmatch(name.lower()) else "?"
        ip = ip if re.fullmatch(r"[0-9a-fA-F.:]{2,45}", ip or "") else "?"
        line = f"{db.now()} {event} ip={ip} name={name}\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > self.MAX_BYTES:
                self.path.replace(self.path.with_name(self.path.name + ".1"))
            with self.path.open("a", encoding="ascii") as f:
                f.write(line)
