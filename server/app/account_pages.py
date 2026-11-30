"""
The account pages: logging in and out, accepting an invite, and your own account.

    GET/POST /login              name + password
    GET/POST /login/totp         the authenticator code, for accounts that have TOTP on
    POST     /logout
    GET/POST /invite/<token>     set your password from an invite or reset link; then you're logged in
    GET      /account            who you are, your projects, change password, TOTP
    POST     /account/password
    GET/POST /account/totp       turn TOTP on: scan the QR code, then type a code to confirm

Every POST from a logged-in page carries the session's CSRF token (auth.csrf_ok). The login and
invite forms have no session yet: the Origin check in main.py covers them, and the invite's own
secret token does too.
"""
import urllib.parse
from urllib.parse import urlparse

import segno
from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app import accounts, auth, db, totp

LOGIN_FAILED = "Wrong name or password."          # the same words whatever was wrong: no hints
TOO_MANY = "Too many tries. Wait 15 minutes, then try again."


def router(site) -> APIRouter:
    r = APIRouter()

    def go(path: str) -> RedirectResponse:
        return RedirectResponse(path, status_code=303)          # 303: the browser follows with GET

    def go_next(next: str, via: str | None = None) -> RedirectResponse:
        """Send the browser on to `next`, the address it was heading for before logging in. With
        `via`, go there first and carry `next` along (the TOTP step).

        `next` comes from the visitor, so it's checked RIGHT HERE, in front of the redirect,
        and anything that isn't a plain path on this site becomes "/". auth.safe_next explains
        why each rule is there.

        The shape follows CodeQL's own recommended fix for its open-redirect rule, step for step
        (PR #20): its checker only accepts a guard in the same function as the redirect, with
        backslashes removed first and urlparse's netloc and scheme both empty. Our allowlist
        refuses backslashes anyway, so the replace() changes nothing we'd accept."""
        target = next.replace("\\", "")
        if not urlparse(target).netloc and not urlparse(target).scheme and auth.NEXT_RE.fullmatch(target):
            # A path on this site. The redirect is made INSIDE this branch: a guard only covers
            # what happens under it.
            if via is not None:
                return RedirectResponse(f"{via}?next={urllib.parse.quote(target, safe='/')}", status_code=303)
            return RedirectResponse(target, status_code=303)
        return RedirectResponse(via or "/", status_code=303)      # anything else: start from the top

    def need_login(path: str) -> RedirectResponse:
        """`path` is always one of this file's own constants ("/account", ...)."""
        return go_next(path, via="/login")

    # --- logging in ------------------------------------------------------------------------------
    @r.get("/login")
    def login_form(request: Request, next: str = "/"):
        with site.conn() as c:
            session = site.session(request, c)
        if session is not None and session.needs_totp:
            return go_next(next, via="/login/totp")
        if session is not None:
            return go_next(next)
        return site.page(request, "login.html", {"next": auth.safe_next(next), "error": None}, None)

    @r.post("/login")
    def login(request: Request, name: str = Form(""), password: str = Form(""), next: str = Form("/")):
        ip, name, next = site.client_ip(request), name.strip().lower(), auth.safe_next(next)

        def refuse(text, status):
            return site.page(request, "login.html", {"next": next, "error": text, "name": name}, None, status)

        if site.throttle.blocked(ip, name):
            site.auth_log.write("login-throttled", ip, name)
            return refuse(TOO_MANY, 429)
        with site.conn() as c:
            user = c.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
            right = auth.password_matches(user["password_hash"] if user else None, password)
            if not right or user["disabled"]:
                site.throttle.failed(ip, name)
                site.auth_log.write("login-failed", ip, name)
                return refuse(LOGIN_FAILED, 401)
            old = site.session(request, c)
            if old is not None:
                auth.end_session(c, old)
            token = auth.start_session(c, user["id"])
        if user["totp_secret"]:
            site.auth_log.write("password-ok", ip, name)
            response = go_next(next, via="/login/totp")
        else:
            site.auth_log.write("login-ok", ip, name)
            response = go_next(next)
        auth.set_session_cookie(response, token)
        return response

    @r.get("/login/totp")
    def totp_form(request: Request, next: str = "/"):
        with site.conn() as c:
            session = site.session(request, c)
        if session is None or not session.needs_totp:
            return go("/login")
        return site.page(request, "login_totp.html", {"next": auth.safe_next(next), "error": None}, session)

    @r.post("/login/totp")
    def totp_check(request: Request, code: str = Form(""), csrf_token: str = Form(""), next: str = Form("/")):
        ip, next = site.client_ip(request), auth.safe_next(next)
        with site.conn() as c:
            session = site.session(request, c)
            if session is None or not session.needs_totp:
                return go("/login")
            name = session.user["name"]
            if not auth.csrf_ok(session, csrf_token):
                return site.page(request, "login_totp.html", {"next": next, "error": "Please try again."}, session, 403)
            if site.throttle.blocked(ip, name):
                site.auth_log.write("login-throttled", ip, name)
                return site.page(request, "login_totp.html", {"next": next, "error": TOO_MANY}, session, 429)
            user = session.user
            step = totp.matching_step(user["totp_secret"], code, user["totp_last_step"])
            # Claim the step with a conditional UPDATE, so the same code can't log in twice even
            # if two requests race.
            if step is None or c.execute("UPDATE users SET totp_last_step = ? WHERE id = ? AND totp_last_step < ?",
                                         (step, user["id"], step)).rowcount != 1:
                site.throttle.failed(ip, name)
                site.auth_log.write("totp-failed", ip, name)
                return site.page(request, "login_totp.html", {"next": next, "error": "That code didn't work. "
                                 "Use the newest code in your app."}, session, 401)
            c.execute("UPDATE sessions SET totp_passed = 1 WHERE token_hash = ?", (session.token_hash,))
        site.auth_log.write("login-ok", ip, name)
        return go_next(next)

    @r.post("/logout")
    def logout(request: Request, csrf_token: str = Form("")):
        with site.conn() as c:
            session = site.session(request, c)
            if session is not None and not auth.csrf_ok(session, csrf_token):
                return go("/")          # not from our own page: ignore it (nothing to log out of otherwise)
            if session is not None:
                auth.end_session(c, session)
        response = go("/")
        auth.clear_session_cookie(response)
        return response

    # --- invites and reset links -----------------------------------------------------------------
    @r.get("/invite/{token}")
    def invite_form(request: Request, token: str):
        with site.conn() as c:
            invite = accounts.open_invite(c, token)
        if invite is None:
            return site.page(request, "message.html", {"title": "Link used or expired", "text":
                             "This link has been used already, or it has expired. Ask Aaron for a new one."}, None, 404)
        return site.page(request, "invite.html", {"invite": invite, "error": None}, None)

    @r.post("/invite/{token}")
    def invite_accept(request: Request, token: str, password: str = Form(""), password2: str = Form("")):
        def refuse(text):
            with site.conn() as c:
                invite = accounts.open_invite(c, token)
            if invite is None:
                return site.page(request, "message.html", {"title": "Link used or expired", "text": text}, None, 404)
            return site.page(request, "invite.html", {"invite": invite, "error": text}, None, 400)

        if password != password2:
            return refuse("The two passwords aren't the same.")
        try:
            with site.conn() as c:       # one transaction: refused = nothing changed
                user_id = accounts.use_invite(c, token, password)
                old = site.session(request, c)
                if old is not None:
                    auth.end_session(c, old)
                auth.end_all_sessions(c, user_id)
                session_token = auth.start_session(c, user_id)
                name = c.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()[0]
        except accounts.Refused as e:
            return refuse(str(e))
        site.auth_log.write("invite-used", site.client_ip(request), name)
        response = go("/account")
        auth.set_session_cookie(response, session_token)
        return response

    # --- your account ----------------------------------------------------------------------------
    def account_page(request, c, session, message=None, error=None, status=200):
        projects = c.execute("SELECT p.id, p.name FROM grants g JOIN projects p ON p.id = g.project_id "
                             "WHERE g.user_id = ? ORDER BY p.name", (session.user["id"],)).fetchall()
        return site.page(request, "account.html", {"projects": projects, "message": message, "error": error,
                                                   "admin_without_totp": session.user["is_admin"] and not session.user["totp_secret"]},
                         session, status)

    @r.get("/account")
    def account(request: Request, totp: str = ""):
        with site.conn() as c:
            session = site.logged_in(request, c)
            if session is None:
                return need_login("/account")
            return account_page(request, c, session, message="TOTP is on." if totp == "on" else None)

    @r.post("/account/password")
    def change_password(request: Request, csrf_token: str = Form(""), current: str = Form(""),
                        new: str = Form(""), new2: str = Form("")):
        with site.conn() as c:
            session = site.logged_in(request, c)
            if session is None:
                return need_login("/account")
            if not auth.csrf_ok(session, csrf_token):
                return account_page(request, c, session, error="Please try again.", status=403)
            if not auth.password_matches(session.user["password_hash"], current):
                site.auth_log.write("password-change-failed", site.client_ip(request), session.user["name"])
                return account_page(request, c, session, error="Your current password isn't right.", status=400)
            problem = auth.password_problem(new) or (None if new == new2 else "The two new passwords aren't the same.")
            if problem:
                return account_page(request, c, session, error=problem, status=400)
            c.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(new), session.user["id"]))
            auth.end_all_sessions(c, session.user["id"], except_token_hash=session.token_hash)
            db.audit(c, session.user["name"], "changed their password")
            return account_page(request, c, session, message="Password changed. Other browsers are logged out.")

    @r.get("/account/totp")
    def totp_setup(request: Request):
        with site.conn() as c:
            session = site.logged_in(request, c)
            if session is None:
                return need_login("/account/totp")
            if session.user["totp_secret"]:
                return go("/account")
            secret = session.totp_pending
            if secret is None:       # the same secret on a reload, so a scanned code keeps working
                secret = totp.new_secret()
                c.execute("UPDATE sessions SET totp_pending = ? WHERE token_hash = ?", (secret, session.token_hash))
        return totp_setup_page(request, session, secret)

    def totp_setup_page(request, session, secret, error=None, status=200):
        uri = totp.setup_uri(secret, session.user["name"])
        # Black on white with a quiet border, whatever the site's colours: some authenticator
        # apps can't read a light-on-dark code.
        qr = segno.make(uri, error="m").svg_inline(scale=5, border=4, dark="#000", light="#fff")
        spaced = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        return site.page(request, "totp_setup.html", {"qr": qr, "secret": spaced, "error": error}, session, status)

    @r.post("/account/totp")
    def totp_confirm(request: Request, csrf_token: str = Form(""), code: str = Form("")):
        with site.conn() as c:
            session = site.logged_in(request, c)
            if session is None:
                return need_login("/account/totp")
            if session.user["totp_secret"] or session.totp_pending is None:
                return go("/account")
            if not auth.csrf_ok(session, csrf_token):
                return totp_setup_page(request, session, session.totp_pending, "Please try again.", 403)
            step = totp.matching_step(session.totp_pending, code, 0)
            if step is None:
                return totp_setup_page(request, session, session.totp_pending,
                                       "That code didn't match. Check the phone's clock, and use the newest code.", 400)
            c.execute("UPDATE users SET totp_secret = ?, totp_last_step = ? WHERE id = ?",
                      (session.totp_pending, step, session.user["id"]))
            c.execute("UPDATE sessions SET totp_pending = NULL, totp_passed = 1 WHERE token_hash = ?",
                      (session.token_hash,))
            # Sessions started before TOTP was on never passed it: log them all out.
            auth.end_all_sessions(c, session.user["id"], except_token_hash=session.token_hash)
            db.audit(c, session.user["name"], "turned on TOTP")
        return go("/account?totp=on")

    return r
