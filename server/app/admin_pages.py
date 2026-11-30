"""
The admin pages: invites, people, grants and project visibility, from a browser (or a phone).

    GET  /admin                              everything on one page, plus the recent audit log
    POST /admin/invite                       new invite link (shown ONCE, on the page that answers)
    POST /admin/invite/<id>/revoke
    POST /admin/user/<name>/reset            password + TOTP off now, reset link shown once
    POST /admin/user/<name>/switch           on / off
    POST /admin/grant                        give or take a private project
    POST /admin/project/<id>/visibility      public / private

Who gets in: an admin account WITH TOTP on, fully logged in (auth.Session.is_admin). Logged out
goes to the login page; anyone else gets 403. Every POST also needs the CSRF token.

Each action is a call into accounts.py, the same code the command-line tool uses, so the two
can't drift apart; the audit log records the admin's own name as "who".

Your OWN account can't be switched off or reset here: one wrong tap would lock you out of the
very page you'd need to undo it. Use the command-line tool on grendle for that (ACCOUNTS.md).
"""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import accounts, auth, db

AUDIT_LINES = 40


def router(site) -> APIRouter:
    r = APIRouter(prefix="/admin")

    def admin_or_refuse(request: Request, c):
        """The admin's session, or the right refusal: login page, or 403."""
        session = site.logged_in(request, c)
        if session is None:
            return None, RedirectResponse("/login?next=/admin", status_code=303)
        if not session.is_admin:
            raise HTTPException(403)
        return session, None

    def admin_page(request, c, session, *, message=None, error=None, link=None, status=200):
        audit = c.execute("SELECT at, who, what FROM audit_log ORDER BY id DESC LIMIT ?", (AUDIT_LINES,)).fetchall()
        projects = db.projects_with_stable(c)
        return site.page(request, "admin.html", {
            "people": accounts.users_overview(c), "invites": accounts.open_invites(c),
            "projects": projects, "private_ids": [p["id"] for p in projects if p["visibility"] == "private"],
            "audit": audit, "message": message, "error": error, "link": link,
        }, session, status)

    def act(request: Request, csrf_token: str, action, done: str):
        """The shape of every admin POST: check who and the CSRF token, do it in one
        transaction, and answer with the admin page saying what happened."""
        with site.conn() as c:
            session, redirect = admin_or_refuse(request, c)
            if redirect:
                return redirect
            if not auth.csrf_ok(session, csrf_token):
                return admin_page(request, c, session, error="Please try again (the form was stale).", status=403)
        try:
            with site.conn() as c:                     # refused = rolled back, nothing changed
                link = action(c, session.user["name"])
        except accounts.Refused as e:
            with site.conn() as c:
                return admin_page(request, c, session, error=str(e), status=400)
        with site.conn() as c:
            return admin_page(request, c, session, message=done, link=link)

    def not_yourself(session_name: str, name: str, what: str):
        if session_name == name.strip().lower():
            raise accounts.Refused(f"You can't {what} your own account here: use the command-line tool "
                                   "on grendle (docs/ACCOUNTS.md), so a wrong tap can't lock you out.")

    @r.get("")
    def overview(request: Request):
        with site.conn() as c:
            session, redirect = admin_or_refuse(request, c)
            return redirect or admin_page(request, c, session)

    @r.post("/invite")
    def invite(request: Request, csrf_token: str = Form(""), name: str = Form(""),
               admin: str = Form(""), projects: list[str] = Form([])):
        return act(request, csrf_token, lambda c, me: accounts.create_invite(
            site.settings, c, name, me, is_admin=admin == "yes", projects=projects),
            f"Invite made for {name.strip().lower()}. Copy the link now: it isn't shown again.")

    @r.post("/invite/{invite_id}/revoke")
    def revoke(request: Request, invite_id: int, csrf_token: str = Form("")):
        return act(request, csrf_token, lambda c, me: accounts.revoke_invite(c, invite_id, me),
                   f"Invite #{invite_id} revoked.")

    @r.post("/user/{name}/reset")
    def reset(request: Request, name: str, csrf_token: str = Form("")):
        def do(c, me):
            not_yourself(me, name, "reset")
            return accounts.create_reset_link(site.settings, c, name, me)
        return act(request, csrf_token, do, f"{name}'s password and TOTP are off, and they're logged out. "
                                            "Send them the reset link below; it isn't shown again.")

    @r.post("/user/{name}/switch")
    def switch(request: Request, name: str, csrf_token: str = Form(""), to: str = Form("")):
        def do(c, me):
            if to not in ("on", "off"):
                raise accounts.Refused("Switch an account on or off.")
            not_yourself(me, name, "switch off")
            accounts.set_disabled(c, name, to == "off", me)
        return act(request, csrf_token, do, f"{name} is switched {to}.")

    @r.post("/grant")
    def grant(request: Request, csrf_token: str = Form(""), user: str = Form(""), project: str = Form(""),
              change: str = Form("")):
        def do(c, me):
            if change == "add":
                accounts.grant(c, user, project, me)
            elif change == "remove":
                accounts.ungrant(c, user, project, me)
            else:
                raise accounts.Refused("Give or take a project.")
        return act(request, csrf_token, do,
                   f"{user}: {'now has' if change == 'add' else 'no longer has'} {project}.")

    @r.post("/project/{project_id}/visibility")
    def visibility(request: Request, project_id: str, csrf_token: str = Form(""), visibility: str = Form("")):
        return act(request, csrf_token, lambda c, me: accounts.set_visibility(c, project_id, visibility, me),
                   f"{project_id} is now {visibility}.")

    return r
