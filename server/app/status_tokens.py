"""
Status tokens: how a PRIVATE project's release workflow asks "is version X published yet?".

A firmware repo's release gate (tools/release_gate.sh) builds a version only if it isn't published
yet. For a public project it asks the public manifest URL. A private project's files answer 404 to
anyone without a grant (access.py), so the gate can't tell; it sends one of these instead.

    plonkflash-admin token add --project plonkadventure --note "PlonkAdventure-client secret"
        prints the token ONCE. It goes in the firmware repo as the secret PLONKFLASH_STATUS_TOKEN.

    GET /api/v1/status/<project>/<version>      Authorization: Bearer <token>
        200 {"published": true}    this version is published
        404 {"published": false}   it isn't (yet)
        401                         no token, a wrong or revoked one, or one for ANOTHER project.
                                    An unknown project answers 401 too, so a stranger learns nothing.

A token can do exactly that one thing, for exactly one project: read a yes or no. The server keeps
only its sha256. Leaked, it tells someone which versions of that one project are out.
"""
import secrets

from app import auth, db

PREFIX = "pfst_"     # "PlonkFlash status token": recognisable in a secrets list or a leak scanner


class Refused(Exception):
    """Can't do it, with a plain-words reason (the admin tool prints it)."""


def create(conn, project_id: str, by: str, note: str = "") -> tuple[int, str]:
    """A new token for one project. Returns (id, the token). The token is never stored or shown again."""
    if db.get_project(conn, project_id) is None:
        raise Refused(f"There's no project {project_id}.")
    token = PREFIX + secrets.token_urlsafe(32)
    token_id = conn.execute(
        "INSERT INTO status_tokens (token_hash, project_id, note, created_by, created) VALUES (?, ?, ?, ?, ?)",
        (auth.token_hash(token), project_id, note.strip()[:200], by, db.now())).lastrowid
    db.audit(conn, by, f"made status token #{token_id} for {project_id}" + (f" ({note.strip()[:200]})" if note.strip() else ""))
    return token_id, token


def project_of(conn, token: str | None) -> str | None:
    """The project this token may ask about, or None if it isn't a live token."""
    if not token or not token.startswith(PREFIX):
        return None
    row = conn.execute("SELECT project_id FROM status_tokens WHERE token_hash = ? AND revoked_at IS NULL",
                       (auth.token_hash(token),)).fetchone()
    return row["project_id"] if row else None


def revoke(conn, token_id: int, by: str) -> None:
    if conn.execute("UPDATE status_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                    (db.now(), token_id)).rowcount != 1:
        raise Refused(f"Status token #{token_id} isn't live (already revoked, or never made).")
    db.audit(conn, by, f"revoked status token #{token_id}")


def listing(conn) -> list:
    return conn.execute("SELECT id, project_id, note, created_by, created, revoked_at FROM status_tokens "
                        "ORDER BY id").fetchall()
