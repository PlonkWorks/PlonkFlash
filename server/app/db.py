"""
The database: one SQLite file. Small, readable, and backed up as a single file.

    projects  a firmware project and the one chip + board its releases are for
    releases  every signed release ever published (never edited, never deleted)
    channels  which release each channel ("stable", later "beta") points at
    audit_log every change made by hand (the admin tool) or by publishing
"""
import contextlib
import datetime
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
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
    if version == 0:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version != SCHEMA_VERSION:
        raise RuntimeError(f"database schema is v{version}, this server expects v{SCHEMA_VERSION}")
    return conn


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


def public_projects(conn):
    """Public projects, each with its current stable version (or None before the first release)."""
    return conn.execute(
        """SELECT p.*, c.version AS stable_version
             FROM projects p LEFT JOIN channels c ON c.project_id = p.id AND c.name = 'stable'
            WHERE p.visibility = 'public' ORDER BY p.name""").fetchall()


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
