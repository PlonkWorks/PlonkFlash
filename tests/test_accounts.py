"""
Step 4c: accounts and private projects, through the real HTTP interface.

The step is done when (PLAN.md, Update 2):
  - a friend's account sees exactly its granted project, and gets 403 on every other private
    file, by URL as well as through the page          → test_a_friend_sees_exactly_their_project
  - an invite link works once, and then never again   → test_an_invite_link_works_exactly_once

The rest covers each lock on its own: TOTP, CSRF, the Origin check, guessing limits, the auth log,
reset links, the cookie, and the schema upgrade grendle's database goes through.

The client talks to https://testserver: the session cookie is Secure, so a browser (and httpx)
only sends it over https.
"""
import base64
import html
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import accounts, admin, auth, db, totp
from app.main import create_app
from test_server import publish, release, env  # noqa: F401  (env is a fixture)

PASSWORD = "correct horse battery staple"


# --- fixtures and helpers --------------------------------------------------------------------------
@pytest.fixture
def site(env):
    """Three projects with a release each: plonkwave (public), secret + hidden (private)."""
    for pid, name, private in (("plonkwave", "PlonkWave", False), ("secret", "Secret", True),
                               ("hidden", "Hidden", True)):
        admin.main(["project", "add", "--id", pid, "--name", name, "--chip", "ESP32-S3",
                    "--board", "m5stack-cores3"] + (["--private"] if private else []))
    setup = TestClient(create_app(env["settings"]))
    for pid in ("plonkwave", "secret", "hidden"):
        assert publish(setup, release(env["key"], "1.2.0", project=pid)).status_code == 201
    return env


def browser(env) -> TestClient:
    """A fresh browser: its own cookie jar, nobody logged in."""
    return TestClient(create_app(env["settings"]), base_url="https://testserver")


def invite_link(env, name, *extra) -> str:
    """Run the admin tool's invite command and return the path of the link it made."""
    with db.session(env["settings"].database) as c:
        link = accounts.create_invite(env["settings"], c, name, "test",
                                      is_admin="--admin" in extra,
                                      projects=[e for e in extra if e != "--admin"])
    return link.url.removeprefix(env["settings"].site_url)


def join(env, name, *extra, password=PASSWORD) -> TestClient:
    """A browser that accepted an invite (and so is logged in)."""
    b = browser(env)
    r = b.post(invite_link(env, name, *extra), data={"password": password, "password2": password})
    assert r.status_code == 200 and r.url.path == "/account", r.text
    return b


def csrf_of(b: TestClient, path="/account") -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', b.get(path).text).group(1)


def log_in(b: TestClient, name, password=PASSWORD, next="/"):
    return b.post("/login", data={"name": name, "password": password, "next": next})


def files_of(pid):
    name = pid.capitalize() if pid != "plonkwave" else "PlonkWave"
    return [f"/p/{pid}", f"/p/{pid}/webflash.json", f"/files/{pid}/1.2.0/{name}-factory-1.2.0.bin",
            f"/files/{pid}/1.2.0/{name}-Launcher-1.2.0.bin", f"/files/{pid}/1.2.0/manifest.json",
            f"/ota/v1/{pid}/stable/manifest.json"]


def turn_on_totp(env, b: TestClient, name) -> str:
    """Go through /account/totp like a person with an authenticator app. Returns the secret."""
    page = b.get("/account/totp")
    assert page.status_code == 200 and "<svg" in page.text
    secret = re.search(r'<p class="secret"><code>([A-Z2-7 ]+)</code>', page.text).group(1).replace(" ", "")
    r = b.post("/account/totp", data={"csrf_token": csrf_of(b, "/account/totp"),
                                      "code": totp.code_at(secret, totp.current_step())})
    assert r.status_code == 200 and "TOTP is on." in r.text
    return secret


def audit_lines(env):
    with db.session(env["settings"].database) as c:
        return [f"{r['who']}: {r['what']}" for r in c.execute("SELECT * FROM audit_log ORDER BY id")]


# --- the two "done when" checks -----------------------------------------------------------------------
def test_a_friend_sees_exactly_their_project(site):
    merry = join(site, "merry", "secret")
    home = merry.get("/").text
    assert "PlonkWave" in home and "Secret" in home and "Hidden" not in home

    for path in files_of("secret") + files_of("plonkwave"):
        assert merry.get(path).status_code == 200, path
    for path in files_of("hidden"):
        assert merry.get(path).status_code == 403, path      # by URL, not only missing from the page


def test_an_invite_link_works_exactly_once(site):
    link = invite_link(site, "merry", "secret")
    first, second = browser(site), browser(site)
    assert first.get(link).status_code == 200
    ok = first.post(link, data={"password": PASSWORD, "password2": PASSWORD})
    assert ok.status_code == 200 and ok.url.path == "/account"

    for b in (first, second):
        assert b.get(link).status_code == 404
        again = b.post(link, data={"password": "another long password", "password2": "another long password"})
        assert again.status_code == 404 and "used already" in again.text
    assert log_in(browser(site), "merry", "another long password").status_code == 401   # nothing changed


def test_two_uses_of_one_invite_at_once_make_one_account(site):
    """The atomic claim, called directly: the second use finds the link already spent."""
    link = invite_link(site, "merry")
    token = link.rsplit("/", 1)[1]
    with db.session(site["settings"].database) as c:
        accounts.use_invite(c, token, PASSWORD)
        with pytest.raises(accounts.Refused, match="used already"):
            accounts.use_invite(c, token, PASSWORD)
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


# --- logged out: private projects don't exist --------------------------------------------------------
def test_logged_out_a_private_project_is_404_and_unlisted(site):
    anyone = browser(site)
    home = anyone.get("/").text
    assert "PlonkWave" in home and "Secret" not in home and "Hidden" not in home
    for path in files_of("secret"):
        assert anyone.get(path).status_code == 404, path
    for path in files_of("plonkwave"):
        assert anyone.get(path).status_code == 200, path


def test_a_browser_gets_a_page_with_a_login_link_not_json(site):
    page = browser(site).get("/p/secret", headers={"accept": "text/html"})
    assert page.status_code == 404 and "Nothing here" in page.text and "/login?next=/p/secret" in page.text
    merry = join(site, "merry")
    page = merry.get("/p/hidden", headers={"accept": "text/html"})
    assert page.status_code == 403 and "Not yours" in page.text
    assert browser(site).get("/p/secret").json() == {"detail": "Not Found"}     # curl, devices: JSON as before


def test_private_files_are_never_kept_in_a_shared_cache(site):
    merry = join(site, "merry", "secret")
    assert merry.get(files_of("secret")[2]).headers["cache-control"].startswith("private,")
    assert merry.get(files_of("plonkwave")[2]).headers["cache-control"].startswith("public,")


# --- logging in and out --------------------------------------------------------------------------------
def test_logging_in_and_out(site):
    join(site, "merry", "secret")
    b = browser(site)
    r = log_in(b, "Merry", next="/p/secret")                  # names are case-insensitive
    assert r.status_code == 200 and r.url.path == "/p/secret"
    assert "merry" in b.get("/").text and "Log out" in b.get("/").text
    b.post("/logout", data={"csrf_token": csrf_of(b)})
    assert b.get("/p/secret").status_code == 404
    assert "Log in" in b.get("/").text


@pytest.mark.parametrize("name, password", [("merry", "wrong password here"), ("nobody", PASSWORD), ("", "")])
def test_a_failed_login_says_the_same_thing_whatever_was_wrong(site, name, password):
    join(site, "merry")
    r = log_in(browser(site), name, password)
    assert r.status_code == 401 and "Wrong name or password." in r.text


def test_the_session_cookie_is_locked_down(site):
    b = browser(site)
    r = b.post(invite_link(site, "merry"), data={"password": PASSWORD, "password2": PASSWORD},
               follow_redirects=False)
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-session=")
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert part.lower() in cookie.lower(), part
    assert "domain" not in cookie.lower()


# Each of these is another site to a browser. Tabs and newlines are deleted from URLs by
# browsers, so "/<tab>/evil.example" is "//evil.example" (CodeQL py/url-redirection, PR #20).
OTHER_SITES = ["//evil.example/", "https://evil.example/", "/\\evil.example", "\\\\evil.example",
               "/\t/evil.example", "/\n/evil.example", "/\r\n/evil.example", "/ /evil.example",
               "/\x00/evil.example", "javascript:alert(1)", "http:evil.example", "evil.example", ""]


@pytest.mark.parametrize("evil", OTHER_SITES)
def test_where_to_go_after_login_is_never_another_site(evil):
    assert auth.safe_next(evil) == "/"


@pytest.mark.parametrize("path", ["/", "/p/secret", "/p/secret?a=1&b=2", "/account", "/files/x/1.2.0/X-factory-1.2.0.bin"])
def test_where_to_go_after_login_keeps_real_paths(path):
    assert auth.safe_next(path) == path


def test_after_login_the_browser_stays_on_this_site(site):
    join(site, "merry")
    for evil in OTHER_SITES:
        r = log_in(browser(site), "merry", next=evil)
        assert r.url.host == "testserver" and r.url.path == "/", repr(evil)


def test_a_switched_off_account_cant_log_in_and_is_logged_out(site):
    merry = join(site, "merry", "secret")
    admin.main(["user", "off", "--name", "merry"])
    assert merry.get("/p/secret").status_code == 404
    assert log_in(browser(site), "merry").status_code == 401
    admin.main(["user", "on", "--name", "merry"])
    assert log_in(browser(site), "merry").status_code == 200


# --- CSRF and the Origin check ----------------------------------------------------------------------------
def test_a_form_from_another_site_is_refused(site):
    join(site, "merry")
    r = browser(site).post("/login", data={"name": "merry", "password": PASSWORD},
                           headers={"origin": "https://evil.example"})
    assert r.status_code == 403 and "another site" in r.text
    assert log_in(browser(site), "merry").status_code == 200        # no Origin header (or ours): fine


def test_forms_without_the_csrf_token_change_nothing(site):
    merry = join(site, "merry", "secret")
    merry.post("/logout", data={})                                  # no token: not logged out
    assert merry.get("/p/secret").status_code == 200
    r = merry.post("/account/password", data={"current": PASSWORD, "new": "a brand new password",
                                              "new2": "a brand new password", "csrf_token": "forged"})
    assert r.status_code == 403
    assert log_in(browser(site), "merry").status_code == 200        # old password still works


# --- passwords --------------------------------------------------------------------------------------------
def test_short_or_mismatched_passwords_are_refused(site):
    link = invite_link(site, "merry")
    b = browser(site)
    assert "at least 12" in b.post(link, data={"password": "short", "password2": "short"}).text
    assert "aren't the same" in html.unescape(b.post(link, data={"password": PASSWORD, "password2": PASSWORD + "!"}).text)
    assert b.get(link).status_code == 200                          # still usable after a refusal


def test_changing_the_password_logs_out_other_browsers(site):
    phone = join(site, "merry", "secret")
    laptop = browser(site)
    log_in(laptop, "merry")
    r = phone.post("/account/password", data={"csrf_token": csrf_of(phone), "current": PASSWORD,
                                             "new": "a brand new password", "new2": "a brand new password"})
    assert "Password changed" in r.text
    assert phone.get("/p/secret").status_code == 200
    assert laptop.get("/p/secret").status_code == 404
    assert log_in(browser(site), "merry", "a brand new password").status_code == 200


def test_passwords_are_stored_as_argon2id(site):
    join(site, "merry")
    with db.session(site["settings"].database) as c:
        stored = c.execute("SELECT password_hash FROM users").fetchone()[0]
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


# --- TOTP and the admin -------------------------------------------------------------------------------------
@pytest.mark.parametrize("unix_time, code", [(59, "287082"), (1111111109, "081804"),
                                             (1234567890, "005924"), (2000000000, "279037")])
def test_totp_matches_the_rfc_6238_test_vectors(unix_time, code):
    """RFC 6238 Appendix B, SHA-1 column (8 digits there; an app shows the last 6)."""
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code_at(secret, totp.current_step(unix_time)) == code


def test_a_totp_code_works_once_and_only_near_its_time():
    secret, now = totp.new_secret(), 1_800_000_000
    step = totp.current_step(now)
    assert totp.matching_step(secret, totp.code_at(secret, step - 1), 0, now) == step - 1   # clock drift
    assert totp.matching_step(secret, totp.code_at(secret, step - 2), 0, now) is None       # too old
    assert totp.matching_step(secret, totp.code_at(secret, step), step, now) is None        # used already
    assert totp.matching_step(secret, "12345", 0, now) is None


def test_an_admin_needs_totp_before_acting_as_admin(site):
    aaron = join(site, "aaron", "--admin")
    page = aaron.get("/account").text
    assert "admin powers need TOTP" in page
    assert aaron.get("/p/secret").status_code == 403               # a friend's view, until TOTP is on

    turn_on_totp(site, aaron, "aaron")
    for path in files_of("secret") + files_of("hidden"):
        assert aaron.get(path).status_code == 200, path            # admin sees every project


def test_logging_in_with_totp_takes_two_steps_and_a_code_works_once(site):
    aaron = join(site, "aaron", "--admin")
    secret = turn_on_totp(site, aaron, "aaron")

    b = browser(site)
    r = log_in(b, "aaron", next="/p/secret")
    assert r.url.path == "/login/totp"
    assert b.get("/p/secret").status_code == 404                   # half logged in = logged out
    code = totp.code_at(secret, totp.current_step() + 1)          # the setup used the current step
    csrf = csrf_of(b, "/login/totp")
    ok = b.post("/login/totp", data={"code": code, "csrf_token": csrf, "next": "/p/secret"})
    assert ok.status_code == 200 and ok.url.path == "/p/secret"

    again = browser(site)
    log_in(again, "aaron")
    r = again.post("/login/totp", data={"code": code, "csrf_token": csrf_of(again, "/login/totp")})
    assert r.status_code == 401 and "didn't work" in html.unescape(r.text)    # the same code twice: no


def test_turning_on_totp_logs_out_sessions_that_never_passed_it(site):
    phone = join(site, "aaron", "--admin")
    laptop = browser(site)
    log_in(laptop, "aaron")
    turn_on_totp(site, phone, "aaron")
    assert laptop.get("/account", follow_redirects=False).status_code == 303


def test_the_totp_setup_page_runs_no_script(site):
    merry = join(site, "merry")
    page = merry.get("/account/totp").text
    assert "<script" not in page.split("<main>")[1] and "<svg" in page


# --- reset links --------------------------------------------------------------------------------------------
def test_a_reset_switches_the_old_password_and_totp_off_at_once(site, capsys):
    aaron = join(site, "aaron", "--admin")
    turn_on_totp(site, aaron, "aaron")
    admin.main(["user", "reset", "--name", "aaron"])
    link = re.search(r"https://flash\.plonklab\.com(/invite/\S+)", capsys.readouterr().out).group(1)

    assert aaron.get("/account", follow_redirects=False).status_code == 303   # logged out everywhere
    assert log_in(browser(site), "aaron").status_code == 401                  # old password is off

    b = browser(site)
    page = b.get(link).text
    assert "NEW PASSWORD" in page and "switched off" in page
    r = b.post(link, data={"password": "my new long password", "password2": "my new long password"})
    assert r.url.path == "/account" and "TOTP off" in r.text
    assert log_in(browser(site), "aaron", "my new long password").url.path == "/"   # no TOTP step now


# --- guessing: limits and the log fail2ban reads --------------------------------------------------------------
def test_too_many_failures_from_one_address_are_refused_for_a_while(site):
    join(site, "merry")
    b = browser(site)
    for _ in range(auth.THROTTLE_PER_IP):
        assert log_in(b, "merry", "wrong password!!").status_code == 401
    r = log_in(b, "merry")                                         # even the right password, now
    assert r.status_code == 429 and "Too many tries" in r.text


def test_the_auth_log_has_one_clean_line_per_event(site):
    join(site, "merry")
    log_in(browser(site), "merry", "wrong password!!")
    log_in(browser(site), "evil\nname=aaron", "x")                 # a forged line, attempted
    log_in(browser(site), "merry")
    lines = site["settings"].auth_log.read_text().splitlines()
    events = [re.fullmatch(r"\S+Z (\S+) ip=\S+ name=(\S+)", line).groups() for line in lines]
    assert events == [("invite-used", "merry"), ("login-failed", "merry"), ("login-failed", "?"), ("login-ok", "merry")]


# --- the admin tool -----------------------------------------------------------------------------------------
def test_the_admin_tool_manages_people(site, capsys):
    admin.main(["invite", "--name", "Merry", "--grant", "secret"])
    out = capsys.readouterr().out
    assert "Invite #1 for merry, with secret" in out and "https://flash.plonklab.com/invite/" in out
    for bad in (["invite", "--name", "merry"], ["invite", "--name", "x y"], ["invite", "--name", "bob", "--grant", "nope"]):
        with pytest.raises(SystemExit, match="refused"):
            admin.main(bad)
    admin.main(["invite", "list"])
    assert "#1" in capsys.readouterr().out
    admin.main(["invite", "revoke", "--id", "1"])
    with pytest.raises(SystemExit, match="isn't open"):
        admin.main(["invite", "revoke", "--id", "1"])

    join(site, "bob")
    admin.main(["grant", "add", "--user", "bob", "--project", "hidden"])
    admin.main(["project", "visibility", "--id", "secret", "public"])
    admin.main(["user", "list"])
    assert re.search(r"bob\s+projects: hidden", capsys.readouterr().out)
    assert browser(site).get("/p/secret").status_code == 200       # now public
    admin.main(["grant", "remove", "--user", "bob", "--project", "hidden"])
    assert "admin: granted hidden to bob" in audit_lines(site)
    assert "admin: took hidden away from bob" in audit_lines(site)


# --- the schema upgrade grendle's database goes through -----------------------------------------------------
def test_a_version_1_database_upgrades_and_keeps_its_releases(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA_V1)
    old.execute("PRAGMA user_version = 1")
    old.execute("INSERT INTO projects VALUES ('plonkwave', 'PlonkWave', '', 'ESP32-S3', 'm5stack-cores3', 'public', 'then')")
    old.commit()
    old.close()

    with db.session(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION      # every migration ran
        assert c.execute("SELECT name FROM projects").fetchone()[0] == "PlonkWave"
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_a_database_from_a_newer_server_is_refused(tmp_path):
    path = tmp_path / "new.sqlite3"
    with db.session(path):
        pass
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="roll forward, not back"):
        db.connect(path)


# --- HEAD (used to be 405) -------------------------------------------------------------------------------------
def test_head_answers_like_get_without_the_body(site):
    b = browser(site)
    for path in files_of("plonkwave")[2:] + ["/healthz"]:
        r = b.head(path)
        assert r.status_code == 200 and r.content == b"", path
    assert b.head(files_of("secret")[2]).status_code == 404


def test_the_throttle_forgets_old_failures_and_never_keeps_successes():
    """Memory grows only with RECENT failures: a flood of random names can't fill it."""
    throttle = auth.LoginThrottle(window=60, per_ip=2, per_name=2)
    for i in range(500):
        assert not throttle.blocked("203.0.113.9", f"nobody{i}")      # asking leaves nothing behind
    assert throttle._failures == {}
    throttle.failed("203.0.113.9", "x" * 10_000)
    assert all(len(name) <= 64 for _, name in throttle._failures)
    throttle.failed("203.0.113.9", "merry")
    assert throttle.blocked("203.0.113.9", "anyone")                  # 2 from this address
    assert not throttle.blocked("198.51.100.7", "someone")            # another address: fine

    throttle.window = 0                                               # time passes: all old now
    assert not throttle.blocked("203.0.113.9", "merry")
    assert ("ip", "203.0.113.9") not in throttle._failures and ("name", "merry") not in throttle._failures


def test_where_to_go_after_the_totp_step_survives_a_query_string(site):
    aaron = join(site, "aaron", "--admin")
    secret = turn_on_totp(site, aaron, "aaron")
    b = browser(site)
    r = log_in(b, "aaron", next="/p/secret?a=1&b=2")
    assert r.url.path == "/login/totp"
    ok = b.post("/login/totp", data={"code": totp.code_at(secret, totp.current_step() + 1),
                                     "csrf_token": csrf_of(b, f"/login/totp?{r.url.query.decode()}"),
                                     "next": dict(r.url.params)["next"]})
    assert ok.url.path == "/p/secret" and ok.url.query == b"a=1&b=2"
