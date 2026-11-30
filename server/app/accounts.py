"""
Managing accounts: invites, reset links, grants, project visibility, switching accounts off.

The admin tool (admin.py, on grendle) and the admin pages both call these, so there is one way to
do each thing, and every change lands in the audit log with who did it.

    invite      Aaron picks a name (and maybe projects); the friend gets a link, sets a password,
                and is logged in. The link works ONCE and for INVITE_DAYS.
    reset link  for a lost password or a lost phone: the account's password and TOTP are switched
                off right away, and the link lets its owner set a new password. RESET_DAYS.
"""
from dataclasses import dataclass

from app import auth, db

INVITE_DAYS = 7
RESET_DAYS = 2


class Refused(Exception):
    """A request that can't be done, with a plain-words reason for the person asking."""


@dataclass(frozen=True)
class Link:
    url: str
    expires: str
    invite_id: int


def _link(settings, conn, kind, name, by, *, user_id=None, is_admin=False, days) -> Link:
    token = auth.new_token()
    expires = auth.utc_in(days=days)
    cur = conn.execute(
        "INSERT INTO invites (token_hash, kind, name, user_id, is_admin, created_by, created, expires) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (auth.token_hash(token), kind, name, user_id, int(is_admin), by, db.now(), expires))
    return Link(f"{settings.site_url}/invite/{token}", expires, cur.lastrowid)


def create_invite(settings, conn, name: str, by: str, *, is_admin=False, projects=()) -> Link:
    name = name.strip().lower()
    if not auth.NAME_RE.fullmatch(name):
        raise Refused("A name is 2-32 characters: a-z, 0-9, dot, dash or underscore, starting with a letter or digit.")
    if conn.execute("SELECT 1 FROM users WHERE name = ?", (name,)).fetchone():
        raise Refused(f"There's already an account called {name}.")
    if conn.execute("SELECT 1 FROM invites WHERE kind = 'new' AND name = ? AND used_at IS NULL AND expires > ?",
                    (name, db.now())).fetchone():
        raise Refused(f"There's already an open invite for {name}. Revoke it first to make a new one.")
    for project_id in projects:
        if db.get_project(conn, project_id) is None:
            raise Refused(f"There's no project {project_id}.")
    link = _link(settings, conn, "new", name, by, is_admin=is_admin, days=INVITE_DAYS)
    for project_id in projects:
        conn.execute("INSERT INTO invite_grants (invite_id, project_id) VALUES (?, ?)", (link.invite_id, project_id))
    extras = (" as admin" if is_admin else "") + (f", with {', '.join(projects)}" if projects else "")
    db.audit(conn, by, f"invited {name}{extras} (invite #{link.invite_id})")
    return link


def create_reset_link(settings, conn, name: str, by: str) -> Link:
    """Switch off the account's password and TOTP NOW, and make a link to set a new password."""
    user = conn.execute("SELECT * FROM users WHERE name = ?", (name.strip().lower(),)).fetchone()
    if user is None:
        raise Refused(f"There's no account called {name}.")
    conn.execute("UPDATE invites SET used_at = ? WHERE kind = 'reset' AND user_id = ? AND used_at IS NULL",
                 (db.now(), user["id"]))                     # only the newest reset link works
    conn.execute("UPDATE users SET password_hash = ?, totp_secret = NULL, totp_last_step = 0 WHERE id = ?",
                 (auth.NO_PASSWORD, user["id"]))
    auth.end_all_sessions(conn, user["id"])
    link = _link(settings, conn, "reset", user["name"], by, user_id=user["id"], days=RESET_DAYS)
    db.audit(conn, by, f"reset {user['name']}: password and TOTP off, reset link #{link.invite_id}")
    return link


def open_invite(conn, token: str):
    """The invite this link's token belongs to, if it's still usable; else None."""
    return conn.execute("SELECT * FROM invites WHERE token_hash = ? AND used_at IS NULL AND expires > ?",
                        (auth.token_hash(token), db.now())).fetchone()


def use_invite(conn, token: str, password: str) -> int:
    """Spend the link and set the password. Returns the user id, ready to log in.

    The link is claimed with ONE conditional UPDATE ("... WHERE used_at IS NULL"). SQLite runs
    writes one at a time, so if two tabs submit at once, exactly one of them gets rowcount 1.
    Everything here happens in the caller's transaction: refused = nothing changed."""
    problem = auth.password_problem(password)
    if problem:
        raise Refused(problem)
    invite = open_invite(conn, token)
    claimed = invite is not None and conn.execute(
        "UPDATE invites SET used_at = ? WHERE id = ? AND used_at IS NULL", (db.now(), invite["id"])).rowcount == 1
    if not claimed:
        raise Refused("This link has been used already, or it has expired. Ask Aaron for a new one.")

    if invite["kind"] == "reset":
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(password), invite["user_id"]))
        db.audit(conn, invite["name"], f"set a new password with reset link #{invite['id']}")
        return invite["user_id"]

    if conn.execute("SELECT 1 FROM users WHERE name = ?", (invite["name"],)).fetchone():
        raise Refused(f"There's already an account called {invite['name']}. Ask Aaron for a new invite.")
    user_id = conn.execute(
        "INSERT INTO users (name, password_hash, is_admin, created) VALUES (?, ?, ?, ?)",
        (invite["name"], auth.hash_password(password), invite["is_admin"], db.now())).lastrowid
    conn.execute("INSERT INTO grants (user_id, project_id) "
                 "SELECT ?, project_id FROM invite_grants WHERE invite_id = ?", (user_id, invite["id"]))
    db.audit(conn, invite["name"], f"joined with invite #{invite['id']}")
    return user_id


def revoke_invite(conn, invite_id: int, by: str) -> None:
    if conn.execute("UPDATE invites SET used_at = ? WHERE id = ? AND used_at IS NULL",
                    (db.now(), invite_id)).rowcount != 1:
        raise Refused(f"Invite #{invite_id} isn't open (already used, revoked, or never made).")
    db.audit(conn, by, f"revoked invite #{invite_id}")


def _user(conn, name):
    user = conn.execute("SELECT * FROM users WHERE name = ?", (name.strip().lower(),)).fetchone()
    if user is None:
        raise Refused(f"There's no account called {name}.")
    return user


def grant(conn, name: str, project_id: str, by: str) -> None:
    user = _user(conn, name)
    if db.get_project(conn, project_id) is None:
        raise Refused(f"There's no project {project_id}.")
    conn.execute("INSERT OR IGNORE INTO grants (user_id, project_id) VALUES (?, ?)", (user["id"], project_id))
    db.audit(conn, by, f"granted {project_id} to {user['name']}")


def ungrant(conn, name: str, project_id: str, by: str) -> None:
    user = _user(conn, name)
    conn.execute("DELETE FROM grants WHERE user_id = ? AND project_id = ?", (user["id"], project_id))
    db.audit(conn, by, f"took {project_id} away from {user['name']}")


def set_disabled(conn, name: str, disabled: bool, by: str) -> None:
    """A switched-off account can't log in, and is logged out everywhere at once."""
    user = _user(conn, name)
    conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (int(disabled), user["id"]))
    if disabled:
        auth.end_all_sessions(conn, user["id"])
    db.audit(conn, by, f"{'switched off' if disabled else 'switched on'} {user['name']}")


def set_visibility(conn, project_id: str, visibility: str, by: str) -> None:
    if visibility not in ("public", "private"):
        raise Refused("Visibility is public or private.")
    if conn.execute("UPDATE projects SET visibility = ? WHERE id = ?", (visibility, project_id)).rowcount != 1:
        raise Refused(f"There's no project {project_id}.")
    db.audit(conn, by, f"made {project_id} {visibility}")


def users_overview(conn) -> list:
    """Every account with its grants, for the admin tool and pages."""
    rows = conn.execute("SELECT * FROM users ORDER BY name").fetchall()
    return [{"name": u["name"], "is_admin": bool(u["is_admin"]), "has_totp": u["totp_secret"] is not None,
             "has_password": u["password_hash"] != auth.NO_PASSWORD, "disabled": bool(u["disabled"]),
             "created": u["created"], "projects": sorted(db.granted_project_ids(conn, u["id"]))}
            for u in rows]


def open_invites(conn) -> list:
    return conn.execute("SELECT id, kind, name, is_admin, created_by, expires FROM invites "
                        "WHERE used_at IS NULL AND expires > ? ORDER BY id", (db.now(),)).fetchall()
