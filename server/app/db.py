"""
The database: one SQLite file. Small, readable, and backed up as a single file.

    projects      a firmware project and the one chip + board its releases are for
    releases      every signed release ever published (never edited, never deleted)
    channels      which release each channel ("stable", later "beta") points at
    audit_log     every change made by hand (the admin tool, the admin pages) or by publishing
  added in v2 (step 4c, accounts):
    users         invited people: friends, and Aaron (the admin)
    grants        "this user may see this private project"
    invites       single-use links: a new account, or a password/TOTP reset for an existing one
    invite_grants the projects a new account gets the moment its invite is used
    sessions      who is logged in (the browser holds a random token, we keep only its hash)
  added in v3 (step 4e, private release gates):
    status_tokens read-only tokens, one project each, that may ask only "is version X published?"

Schema changes are MIGRATIONS: numbered SQL scripts that run once, in order, each in its own
transaction. A database is never rebuilt, so grendle keeps every release across an upgrade.
"""
import contextlib
import datetime
import sqlite3
from pathlib import Path

# Version 1: what 4a and 4b shipped with. Never edit it: grendle's database was made from it.
SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,                 -- "plonkwave": the manifest's "project"
    name        TEXT NOT NULL,                    -- "PlonkWave": what people see
    description TEXT NOT NULL DEFAULT '',
    chip        TEXT NOT NULL,                    -- "ESP32-S3"
    board       TEXT NOT NULL,                    -- "m5stack-cores3"
    visibility  TEXT NOT NULL CHECK (visibility IN ('public', 'private')),
    created     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    project_id      TEXT NOT NULL REFERENCES projects(id),
    version         TEXT NOT NULL,
    major INTEGER NOT NULL, minor INTEGER NOT NULL, patch INTEGER NOT NULL,
    manifest        BLOB NOT NULL,                -- the exact signed bytes
    signature       BLOB NOT NULL,
    key_fingerprint TEXT NOT NULL,                -- which trusted key signed it
    notes           TEXT NOT NULL DEFAULT '',
    released        TEXT NOT NULL,                -- from the manifest (information only)
    published_at    TEXT NOT NULL,
    PRIMARY KEY (project_id, version)
);
CREATE TABLE IF NOT EXISTS channels (
    project_id TEXT NOT NULL REFERENCES projects(id),
    name       TEXT NOT NULL CHECK (name IN ('stable', 'beta')),
    version    TEXT NOT NULL,
    PRIMARY KEY (project_id, name),
    FOREIGN KEY (project_id, version) REFERENCES releases(project_id, version)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id   INTEGER PRIMARY KEY,
    at   TEXT NOT NULL,
    who  TEXT NOT NULL,
    what TEXT NOT NULL
);
"""

# Each migration takes the database from version N-1 to N. It runs inside one transaction
# together with the version number change, so it either happens completely or not at all.
MIGRATIONS = {
    2: """
CREATE TABLE users (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- what they log in with: "merry"
    password_hash  TEXT NOT NULL,                        -- argon2id; "!" = no password yet (reset pending)
    is_admin       INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    totp_secret    TEXT,                                 -- base32; NULL = no TOTP
    totp_last_step INTEGER NOT NULL DEFAULT 0,           -- the last code accepted, so it can't be used twice
    disabled       INTEGER NOT NULL DEFAULT 0 CHECK (disabled IN (0, 1)),
    created        TEXT NOT NULL
);
CREATE TABLE grants (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, project_id)
);
CREATE TABLE invites (
    id         INTEGER PRIMARY KEY,                      -- what the admin tool calls it (the token is secret)
    token_hash TEXT NOT NULL UNIQUE,                     -- sha256 of the link's token
    kind       TEXT NOT NULL CHECK (kind IN ('new', 'reset')),
    name       TEXT NOT NULL COLLATE NOCASE,             -- the account it makes, or resets
    user_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,   -- reset links only
    is_admin   INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    created_by TEXT NOT NULL,
    created    TEXT NOT NULL,
    expires    TEXT NOT NULL,
    used_at    TEXT                                      -- set once, atomically: a link works one time
);
CREATE TABLE invite_grants (
    invite_id  INTEGER NOT NULL REFERENCES invites(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    PRIMARY KEY (invite_id, project_id)
);
CREATE TABLE sessions (
    token_hash  TEXT PRIMARY KEY,                        -- sha256 of the cookie's token
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token  TEXT NOT NULL,                           -- every form on the site carries it
    totp_passed INTEGER NOT NULL DEFAULT 0 CHECK (totp_passed IN (0, 1)),
    totp_pending TEXT,                                   -- a TOTP secret being set up, until confirmed
    created     TEXT NOT NULL,
    expires     TEXT NOT NULL
);
""",
    3: """
CREATE TABLE status_tokens (
    id          INTEGER PRIMARY KEY,                     -- what the admin tool calls it (the token is secret)
    token_hash  TEXT NOT NULL UNIQUE,                    -- sha256 of the token
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    note        TEXT NOT NULL DEFAULT '',                -- where it lives: "PlonkAdventure-client secret"
    created_by  TEXT NOT NULL,
    created     TEXT NOT NULL,
    revoked_at  TEXT                                     -- set = the token answers 401 from then on
);
""",
}
SCHEMA_VERSION = max(MIGRATIONS)


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path) -> sqlite3.Connection:
    """Open the database, creating it the first time. One connection per request."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")     # readers never wait for the publisher
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"database schema is v{version}, but this server only knows up to "
                           f"v{SCHEMA_VERSION}: it's older than the database (roll forward, not back)")
    if version == 0:
        _run_in_one_transaction(conn, SCHEMA_V1, 1)
        version = 1
    while version < SCHEMA_VERSION:
        version += 1
        _run_in_one_transaction(conn, MIGRATIONS[version], version)
    return conn


def _run_in_one_transaction(conn: sqlite3.Connection, script: str, new_version: int) -> None:
    """Run a schema script and set the version number, all or nothing. (SQLite keeps
    user_version inside the database file, so it's part of the transaction too.)"""
    conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {new_version};\nCOMMIT;")


@contextlib.contextmanager
def session(path: Path):
    """`with session(path) as c:` commits at the end (rolls back on an error) and always closes.

    (A plain `with sqlite3.connect(...)` commits but never closes the connection.)
    """
    conn = connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def audit(conn: sqlite3.Connection, who: str, what: str) -> None:
    conn.execute("INSERT INTO audit_log (at, who, what) VALUES (?, ?, ?)", (now(), who, what))


def get_project(conn, project_id):
    return conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()


def projects_with_stable(conn):
    """Every project, each with its current stable version (or None before the first release).
    Who may see which of them is access.py's job."""
    return conn.execute(
        """SELECT p.*, c.version AS stable_version
             FROM projects p LEFT JOIN channels c ON c.project_id = p.id AND c.name = 'stable'
            ORDER BY p.name""").fetchall()


def granted_project_ids(conn, user_id) -> set:
    return {r[0] for r in conn.execute("SELECT project_id FROM grants WHERE user_id = ?", (user_id,))}


def channel_release(conn, project_id, channel="stable"):
    return conn.execute(
        """SELECT r.* FROM channels c JOIN releases r
               ON r.project_id = c.project_id AND r.version = c.version
            WHERE c.project_id = ? AND c.name = ?""", (project_id, channel)).fetchone()


def releases_of(conn, project_id):
    """Newest first."""
    return conn.execute(
        "SELECT * FROM releases WHERE project_id = ? ORDER BY major DESC, minor DESC, patch DESC",
        (project_id,)).fetchall()


def get_release(conn, project_id, version):
    return conn.execute("SELECT * FROM releases WHERE project_id = ? AND version = ?",
                        (project_id, version)).fetchone()
