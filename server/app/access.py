"""
Who may see which project. Every page, file and OTA route asks here; nothing else decides.

                    logged out    friend, no grant    friend, granted    admin (with TOTP)
    public project  yes           yes                 yes                yes
    private project 404           403                 yes                yes

- Logged out, a private project answers like one that doesn't exist (404), so its name isn't
  given away. The 404 page offers a login link, for a friend who simply isn't logged in yet.
- A friend who is logged in gets 403 on private projects that aren't theirs.
- "Everything" means everything (Aaron, 2026-11-30): the pages, esp-web-tools' manifest, every
  release file INCLUDING the Launcher/OTA image, and the /ota/ manifests. PLAN.md planned public
  OTA images for private projects; that waits until OTA resumes, and is decided again then.
"""
from fastapi import HTTPException

from app import db
from app.auth import Session
from app.paths import safe_component


def may_see(session: Session | None, project, granted: set) -> bool:
    if project["visibility"] == "public":
        return True
    if session is None or session.needs_totp:
        return False
    return session.is_admin or project["id"] in granted


def visible_projects(conn, session: Session | None) -> list:
    """The project cards this visitor sees, each with its stable version."""
    granted = _granted(conn, session)
    return [p for p in db.projects_with_stable(conn) if may_see(session, p, granted)]


def project_or_refuse(conn, project_id: str, session: Session | None):
    """The project, if this visitor may see it. Otherwise 404 or 403, as in the table above."""
    try:
        safe_component(project_id)
    except ValueError:
        raise HTTPException(404)
    project = db.get_project(conn, project_id)
    if project is None:
        raise HTTPException(404)
    if may_see(session, project, _granted(conn, session)):
        return project
    logged_in = session is not None and not session.needs_totp
    raise HTTPException(403 if logged_in else 404)


def _granted(conn, session: Session | None) -> set:
    if session is None or session.needs_totp:
        return set()
    return db.granted_project_ids(conn, session.user["id"])
