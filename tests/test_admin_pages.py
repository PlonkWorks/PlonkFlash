"""
Step 4c, part 2: the admin pages at /admin.

Who gets in (an admin account, TOTP on, fully logged in), and that every action works from the
page AND lands in the audit log under the admin's own name. The actions themselves are
accounts.py, already tested through the command-line tool in test_accounts.py.
"""
import html
import re

import pytest

from app import admin
from test_accounts import PASSWORD, browser, csrf_of, join, log_in, site, turn_on_totp  # noqa: F401 (site: fixture)
from test_server import env  # noqa: F401  (fixture)


@pytest.fixture
def aaron(site):
    """Aaron's browser: admin, TOTP on, logged in."""
    b = join(site, "aaron", "--admin")
    turn_on_totp(site, b, "aaron")
    return b


def post(b, path, **data):
    return b.post(path, data={"csrf_token": csrf_of(b, "/admin"), **data})


def text(r):
    return html.unescape(r.text)


def shown_link(r) -> str:
    """The one-time link the admin page shows, as a path."""
    return re.search(r'<code class="copyme">https://flash\.plonklab\.com(/invite/[^<]+)</code>', r.text).group(1)


# --- who gets in --------------------------------------------------------------------------------------
def test_logged_out_goes_to_the_login_page(site):
    r = browser(site).get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/admin"


def test_a_friend_and_an_admin_without_totp_get_403(site):
    for b in (join(site, "merry"), join(site, "bob", "--admin")):
        assert b.get("/admin").status_code == 403
        assert b.post("/admin/project/secret/visibility",
                      data={"csrf_token": csrf_of(b), "visibility": "public"}).status_code == 403
        assert 'href="/admin"' not in b.get("/").text                 # no menu link either
    assert browser(site).get("/p/secret").status_code == 404           # nothing changed


def test_the_admin_sees_the_page_and_the_menu_link(aaron):
    page = aaron.get("/admin")
    assert page.status_code == 200 and 'href="/admin"' in page.text
    for part in ("PEOPLE", "PROJECTS", "INVITE", "AUDIT LOG", "aaron"):
        assert part in page.text, part


# --- every action -------------------------------------------------------------------------------------
def test_an_invite_made_on_the_page_works(site, aaron):
    r = post(aaron, "/admin/invite", name="Merry", projects=["secret"])
    assert "Invite made for merry" in text(r)
    friend = browser(site)
    assert friend.post(shown_link(r), data={"password": PASSWORD, "password2": PASSWORD}).url.path == "/account"
    assert friend.get("/p/secret").status_code == 200 and friend.get("/p/hidden").status_code == 403
    assert "#1 new · merry" not in text(aaron.get("/admin"))           # used: no longer open


def test_a_refused_invite_says_why_and_changes_nothing(aaron):
    r = post(aaron, "/admin/invite", name="aaron")
    assert r.status_code == 400 and "already an account called aaron" in text(r)
    r = post(aaron, "/admin/invite", name="merry", projects=["nope"])
    assert r.status_code == 400 and "no project nope" in text(r)
    assert "merry" not in aaron.get("/admin").text.split("OPEN LINKS")[1].split("AUDIT")[0]


def test_giving_and_taking_a_project(site, aaron):
    merry = join(site, "merry")
    assert merry.get("/p/hidden").status_code == 403
    assert "now has hidden" in text(post(aaron, "/admin/grant", user="merry", project="hidden", change="add"))
    assert merry.get("/p/hidden").status_code == 200
    assert "no longer has hidden" in text(post(aaron, "/admin/grant", user="merry", project="hidden", change="remove"))
    assert merry.get("/p/hidden").status_code == 403


def test_making_a_project_public_and_private(site, aaron):
    post(aaron, "/admin/project/secret/visibility", visibility="public")
    assert browser(site).get("/p/secret").status_code == 200
    post(aaron, "/admin/project/secret/visibility", visibility="private")
    assert browser(site).get("/p/secret").status_code == 404
    assert post(aaron, "/admin/project/secret/visibility", visibility="sideways").status_code == 400


def test_switching_someone_off_and_on(site, aaron):
    merry = join(site, "merry", "secret")
    post(aaron, "/admin/user/merry/switch", to="off")
    assert merry.get("/p/secret").status_code == 404
    post(aaron, "/admin/user/merry/switch", to="on")
    assert log_in(browser(site), "merry").status_code == 200


def test_a_reset_from_the_page(site, aaron):
    merry = join(site, "merry", "secret")
    r = post(aaron, "/admin/user/merry/reset")
    assert "reset link" in text(r)
    assert merry.get("/p/secret").status_code == 404                  # logged out at once
    b = browser(site)
    assert b.post(shown_link(r), data={"password": "a fresh long password", "password2": "a fresh long password"}).url.path == "/account"


def test_revoking_an_open_invite(site, aaron):
    r = post(aaron, "/admin/invite", name="merry")
    link = shown_link(r)
    invite_id = re.search(r'action="/admin/invite/(\d+)/revoke"', aaron.get("/admin").text).group(1)
    assert "revoked" in text(post(aaron, f"/admin/invite/{invite_id}/revoke"))
    assert browser(site).get(link).status_code == 404


@pytest.mark.parametrize("path, data", [("/admin/user/aaron/switch", {"to": "off"}), ("/admin/user/aaron/reset", {})])
def test_the_admin_cant_lock_themselves_out_from_the_page(aaron, path, data):
    r = post(aaron, path, **data)
    assert r.status_code == 400 and "command-line tool" in text(r)
    assert aaron.get("/admin").status_code == 200                     # still in


# --- CSRF, and the audit trail -------------------------------------------------------------------------
def test_an_admin_form_without_the_csrf_token_does_nothing(site, aaron):
    r = aaron.post("/admin/project/secret/visibility", data={"visibility": "public"})
    assert r.status_code == 403
    assert browser(site).get("/p/secret").status_code == 404


def test_changes_are_audited_under_the_admins_name(site, aaron, capsys):
    join(site, "merry")
    post(aaron, "/admin/grant", user="merry", project="secret", change="add")
    page = text(aaron.get("/admin"))
    assert re.search(r"<td>aaron</td><td>granted secret to merry</td>", page)
    admin.main(["user", "list"])                                     # the CLI sees the same state
    assert re.search(r"merry\s+projects: secret", capsys.readouterr().out)
