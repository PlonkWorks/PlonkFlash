"""
Step 4e: status tokens, so a PRIVATE project's release gate can ask "is version X published?".

The endpoint must tell the token's own project's status, and nothing else to anyone: no token, a
wrong token, a revoked token, a token for another project and an unknown project all look the same.
"""
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import admin, auth, db, status_tokens
from app.main import create_app
from test_server import env, publish, release  # noqa: F401  (env is a fixture)


@pytest.fixture
def site(env):
    """secret + other (private, one release each) and plonkwave (public)."""
    for pid, private in (("secret", True), ("other", True), ("plonkwave", False)):
        admin.main(["project", "add", "--id", pid, "--name", pid.capitalize(), "--chip", "ESP32-S3",
                    "--board", "m5stack-cores3"] + (["--private"] if private else []))
    client = TestClient(create_app(env["settings"]))
    for pid in ("secret", "other", "plonkwave"):
        assert publish(client, release(env["key"], "1.2.0", project=pid)).status_code == 201
    return {**env, "client": client}


def new_token(site, project, capsys, note="test"):
    admin.main(["token", "add", "--project", project, "--note", note])
    return re.search(r"\b(pfst_\S+)", capsys.readouterr().out).group(1)


def ask(site, project, version, token):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return site["client"].get(f"/api/v1/status/{project}/{version}", headers=headers)


def test_the_token_tells_its_projects_status(site, capsys):
    token = new_token(site, "secret", capsys)
    yes = ask(site, "secret", "1.2.0", token)
    assert yes.status_code == 200 and yes.json() == {"project": "secret", "version": "1.2.0", "published": True}
    assert yes.headers["cache-control"] == "no-store"
    no = ask(site, "secret", "1.3.0", token)
    assert no.status_code == 404 and no.json()["published"] is False
    assert ask(site, "secret", "not-a-version", token).status_code == 404


@pytest.mark.parametrize("who", ["none", "empty", "garbage", "other-project", "unknown-project", "no-bearer"])
def test_everything_else_gets_the_same_401(site, capsys, who):
    token = new_token(site, "secret", capsys)
    project, sent = "secret", token
    if who == "none":            sent = None
    elif who == "empty":         sent = ""
    elif who == "garbage":       sent = "pfst_" + "x" * 43
    elif who == "other-project": project = "other"            # a real token, the wrong project
    elif who == "unknown-project": project = "nothing-here"
    if who == "no-bearer":
        r = site["client"].get(f"/api/v1/status/{project}/1.2.0", headers={"Authorization": token})
    else:
        r = ask(site, project, "1.2.0", sent)
    assert r.status_code == 401
    assert r.json() == {"detail": "a status token for this project is needed"}   # same words every time


def test_a_revoked_token_stops_working(site, capsys):
    token = new_token(site, "secret", capsys)
    admin.main(["token", "revoke", "--id", "1"])
    assert ask(site, "secret", "1.2.0", token).status_code == 401
    with pytest.raises(SystemExit, match="isn't live"):
        admin.main(["token", "revoke", "--id", "1"])


def test_a_token_opens_no_other_door(site, capsys):
    """It answers yes/no for one project: no files, no pages, no OTA manifest, no publishing."""
    token = new_token(site, "secret", capsys)
    h = {"Authorization": f"Bearer {token}"}
    c = site["client"]
    for path in ("/p/secret", "/p/secret/webflash.json", "/files/secret/1.2.0/manifest.json",
                 "/ota/v1/secret/stable/manifest.json"):
        assert c.get(path, headers=h).status_code == 404, path
    assert c.post("/api/v1/publish", headers=h).status_code == 401


def test_only_the_hash_is_stored_and_the_cli_shows_it_once(site, capsys):
    token = new_token(site, "secret", capsys, note="PlonkAdventure-client secret")
    with db.session(site["settings"].database) as c:
        row = c.execute("SELECT * FROM status_tokens").fetchone()
    assert row["token_hash"] == auth.token_hash(token) and token not in repr(dict(row))
    admin.main(["token", "list"])
    out = capsys.readouterr().out
    assert "#1" in out and "secret" in out and "live" in out and "PlonkAdventure-client secret" in out
    assert token not in out
    with pytest.raises(SystemExit, match="no project nope"):
        admin.main(["token", "add", "--project", "nope"])


def test_tokens_are_audited(site, capsys):
    new_token(site, "secret", capsys, note="for the gate")
    admin.main(["token", "revoke", "--id", "1"])
    with db.session(site["settings"].database) as c:
        lines = [r["what"] for r in c.execute("SELECT what FROM audit_log")]
    assert "made status token #1 for secret (for the gate)" in lines and "revoked status token #1" in lines


def test_a_version_2_database_upgrades_and_keeps_its_accounts(tmp_path):
    """grendle runs v2 today: going to v3 must keep releases, accounts and grants."""
    path = tmp_path / "v2.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA_V1)
    old.executescript(db.MIGRATIONS[2])
    old.execute("PRAGMA user_version = 2")
    old.execute("INSERT INTO projects VALUES ('secret', 'Secret', '', 'ESP32-S3', 'b', 'private', 'then')")
    old.execute("INSERT INTO users (name, password_hash, is_admin, created) VALUES ('aaron', 'x', 1, 'then')")
    old.execute("INSERT INTO grants VALUES (1, 'secret')")
    old.commit()
    old.close()
    with db.session(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3
        assert c.execute("SELECT name FROM users").fetchone()[0] == "aaron"
        assert c.execute("SELECT project_id FROM grants").fetchone()[0] == "secret"
        token_id, token = status_tokens.create(c, "secret", "test")
        assert status_tokens.project_of(c, token) == "secret"
