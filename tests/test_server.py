"""
The PlonkFlash server, end to end through its HTTP interface: publish a signed release, then
see it on the pages, in esp-web-tools' manifest and as files. Then try every way a publish
should be refused, and check that a refused publish stores nothing at all.

Releases are signed with a throwaway key made per test (the server trusts only that key here).
"""
import hashlib
import json
import os

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app import admin, config, db
from app.main import ESP_WEB_TOOLS, create_app
from conftest import ROOT, VECTORS
from plonkmanifest import manifest_bytes

TOKEN = "test-publish-token"


# --- fixtures --------------------------------------------------------------------------------
def make_key(path):
    key = ec.generate_private_key(ec.SECP256R1())
    path.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo))
    return key


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fresh data folder and a trusted key. The same settings reach the app and the admin tool."""
    signing_key = make_key(tmp_path / "trusted.pub.pem")
    monkeypatch.setenv("PLONKFLASH_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PLONKFLASH_PUBLISH_TOKEN", TOKEN)
    monkeypatch.setenv("PLONKFLASH_TRUSTED_KEYS", str(tmp_path / "trusted.pub.pem"))
    return {"key": signing_key, "tmp": tmp_path, "settings": config.from_env()}


@pytest.fixture
def client(env):
    admin.main(["project", "add", "--id", "plonkwave", "--name", "PlonkWave", "--chip", "ESP32-S3",
                "--board", "m5stack-cores3", "--description", "Internet radio for the CoreS3"])
    return TestClient(create_app(env["settings"]))


def names_for(version, project="plonkwave"):
    """The release names (plonkmanifest.image_file_names): (factory, Launcher)."""
    name = {"plonkwave": "PlonkWave"}.get(project, project.capitalize())
    return f"{name}-factory-{version}.bin", f"{name}-Launcher-{version}.bin"


def release(key, version="1.2.0", project="plonkwave", chip="ESP32-S3", board="m5stack-cores3", notes="Test.",
            legacy_names=False):
    """A signed release: (manifest bytes, signature, firmware, factory). legacy_names: like the
    releases signed before the naming rule (PlonkWave 1.0.1), firmware.bin and factory.bin."""
    firmware, factory = os.urandom(3000), os.urandom(5000)
    factory_name, ota_name = ("factory.bin", "firmware.bin") if legacy_names else names_for(version, project)

    def image(data, host, name):
        return {"url": f"https://{host}/files/{project}/{version}/{name}", "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}
    manifest = manifest_bytes({
        "schema": 1, "project": project, "version": version, "chip": chip, "board": board,
        "released": "2026-11-29T10:00:00Z",
        "ota": image(firmware, "ota.plonklab.com", ota_name),
        "factory": image(factory, "flash.plonklab.com", factory_name),
        "notes": notes})
    signature = key.sign(manifest, ec.ECDSA(hashes.SHA256()))      # DER, like openssl writes
    return manifest, signature, firmware, factory


def publish(client, parts, token=TOKEN):
    manifest, signature, firmware, factory = parts
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return client.post("/api/v1/publish", headers=headers, files={
        "manifest": ("manifest.json", manifest), "signature": ("manifest.sig", signature),
        "firmware": ("firmware.bin", firmware), "factory": ("factory.bin", factory)})


def nothing_stored(env):
    files = env["settings"].files_dir
    with db.session(env["settings"].database) as c:
        count = c.execute("SELECT COUNT(*) FROM releases").fetchone()[0]
    return count == 0 and (not files.exists() or not any(files.rglob("*")))


# --- the happy path ----------------------------------------------------------------------------
def test_a_signed_release_appears_everywhere(client, env):
    parts = release(env["key"], "1.2.0", notes="Station logos.")
    r = publish(client, parts)
    assert r.status_code == 201, r.text
    assert r.json() == {"project": "plonkwave", "version": "1.2.0", "stable": "1.2.0", "new": True}

    home = client.get("/")
    assert home.status_code == 200 and "PlonkWave" in home.text and "v1.2.0" in home.text

    page = client.get("/p/plonkwave")
    assert page.status_code == 200
    assert "Flash PlonkWave 1.2.0" in page.text and "Station logos." in page.text
    js = f"vendor/{ESP_WEB_TOOLS}/install-button.js"
    assert f'src="/static/{js}?v={static_hash(js)}"' in page.text

    wf = client.get("/p/plonkwave/webflash.json").json()
    assert wf["name"] == "PlonkWave" and wf["version"] == "1.2.0"
    assert wf["builds"] == [{"chipFamily": "ESP32-S3",
                             "parts": [{"path": "/files/plonkwave/1.2.0/PlonkWave-factory-1.2.0.bin", "offset": 0}]}]

    for name, data in (("manifest.json", parts[0]), ("manifest.sig", parts[1]),
                       ("PlonkWave-Launcher-1.2.0.bin", parts[2]), ("PlonkWave-factory-1.2.0.bin", parts[3])):
        f = client.get(f"/files/plonkwave/1.2.0/{name}")
        assert f.status_code == 200 and f.content == data, name
        assert "immutable" in f.headers["cache-control"]

    assert client.get("/ota/v1/plonkwave/stable/manifest.json").content == parts[0]
    assert client.get("/ota/v1/plonkwave/stable/manifest.sig").content == parts[1]


def test_the_phase_2_test_vector_release_publishes(env, monkeypatch):
    """The real tool-made vector (signed by plonk-release) goes through the real server."""
    monkeypatch.setenv("PLONKFLASH_TRUSTED_KEYS", str(VECTORS / "test-signing.pub.pem"))
    settings = config.from_env()
    admin.main(["project", "add", "--id", "plonkwave", "--name", "PlonkWave", "--chip", "ESP32-S3",
                "--board", "m5stack-cores3"])
    client = TestClient(create_app(settings))
    parts = tuple((VECTORS / n).read_bytes() for n in ("manifest.json", "manifest.sig", "firmware.bin", "factory.bin"))
    assert publish(client, parts).status_code == 201
    with db.session(settings.database) as c:
        row = c.execute("SELECT key_fingerprint FROM releases").fetchone()
    on_record = json.loads((VECTORS / "cases.json").read_text())["signing_key_fingerprint"]
    assert row["key_fingerprint"] == on_record      # the server's fingerprint = the tool's


def test_publishing_the_same_release_again_is_harmless(client, env):
    parts = release(env["key"])
    assert publish(client, parts).status_code == 201
    again = publish(client, parts)
    assert again.status_code == 200 and again.json()["new"] is False


def test_a_newer_release_becomes_current_and_the_old_one_stays_downloadable(client, env):
    old, new = release(env["key"], "1.2.0"), release(env["key"], "1.3.0")
    assert publish(client, old).status_code == 201
    assert publish(client, new).status_code == 201
    assert client.get("/p/plonkwave/webflash.json").json()["version"] == "1.3.0"
    assert client.get("/files/plonkwave/1.2.0/PlonkWave-factory-1.2.0.bin").content == old[3]
    page = client.get("/p/plonkwave").text
    assert page.index("1.3.0") < page.index("1.2.0")       # newest first


# --- file names: what each release's signed manifest says ------------------------------------------
def test_the_page_links_each_release_by_its_own_names(client, env):
    publish(client, release(env["key"], "1.0.1", legacy_names=True))
    publish(client, release(env["key"], "1.0.2"))
    page = client.get("/p/plonkwave").text
    for path in ("/files/plonkwave/1.0.2/PlonkWave-factory-1.0.2.bin", "/files/plonkwave/1.0.2/PlonkWave-Launcher-1.0.2.bin",
                 "/files/plonkwave/1.0.1/factory.bin", "/files/plonkwave/1.0.1/firmware.bin"):
        assert f'href="{path}"' in page, path
        assert client.get(path).status_code == 200, path


def test_a_release_is_served_only_under_the_names_it_was_signed_with(client, env):
    new = release(env["key"], "1.0.2")
    publish(client, new)
    assert client.get("/files/plonkwave/1.0.2/PlonkWave-Launcher-1.0.2.bin").content == new[2]
    for name in ("firmware.bin", "factory.bin", "PlonkWave-Launcher-1.0.1.bin", "plonkwave-factory-1.0.2.bin"):
        assert client.get(f"/files/plonkwave/1.0.2/{name}").status_code == 404, name


def test_a_release_signed_before_the_naming_rule_keeps_its_names(client, env):
    """PlonkWave 1.0.1's manifest is signed with firmware.bin / factory.bin: those keep working."""
    old = release(env["key"], "1.0.1", legacy_names=True)
    assert publish(client, old).status_code == 201
    assert client.get("/files/plonkwave/1.0.1/firmware.bin").content == old[2]
    assert client.get("/files/plonkwave/1.0.1/factory.bin").content == old[3]
    assert client.get("/files/plonkwave/1.0.1/PlonkWave-factory-1.0.1.bin").status_code == 404
    assert client.get("/p/plonkwave/webflash.json").json()["builds"][0]["parts"][0]["path"] == \
        "/files/plonkwave/1.0.1/factory.bin"


def test_a_manifest_whose_urls_are_not_where_the_server_serves_them_is_refused(client, env):
    manifest, signature, firmware, factory = release(env["key"], "1.2.0")
    m = json.loads(manifest)
    m["ota"]["url"] = "https://ota.plonklab.com/downloads/PlonkWave-Launcher-1.2.0.bin"
    moved = manifest_bytes(m)
    r = publish(client, (moved, env["key"].sign(moved, ec.ECDSA(hashes.SHA256())), firmware, factory))
    assert r.status_code == 400 and "/files/<project>/<version>/<file>" in r.text
    assert nothing_stored(env)


# --- every refusal, and that it stores nothing ---------------------------------------------------
@pytest.mark.parametrize("token, status", [(None, 401), ("wrong", 401), ("", 401)])
def test_without_the_token_nothing_is_published(client, env, token, status):
    assert publish(client, release(env["key"]), token=token).status_code == status
    assert nothing_stored(env)


def test_publishing_is_off_when_no_token_is_configured(env, monkeypatch):
    monkeypatch.setenv("PLONKFLASH_PUBLISH_TOKEN", "")
    client = TestClient(create_app(config.from_env()))
    assert publish(client, release(env["key"])).status_code == 503


def test_a_release_signed_by_another_key_is_refused(client, env):
    stranger = ec.generate_private_key(ec.SECP256R1())
    r = publish(client, release(stranger))
    assert r.status_code == 400 and "isn't signed by a trusted release key" in r.text
    assert nothing_stored(env)


def test_a_manifest_changed_after_signing_is_refused(client, env):
    manifest, signature, firmware, factory = release(env["key"], "1.2.0")
    tampered = manifest.replace(b'"1.2.0"', b'"9.9.9"', 1)
    assert publish(client, (tampered, signature, firmware, factory)).status_code == 400
    assert nothing_stored(env)


def test_images_that_differ_from_the_signed_manifest_are_refused(client, env):
    manifest, signature, firmware, factory = release(env["key"])
    r = publish(client, (manifest, signature, firmware, os.urandom(len(factory))))
    assert r.status_code == 400 and "factory image doesn't match" in r.text
    assert nothing_stored(env)


def test_an_unregistered_project_is_refused(client, env):
    assert publish(client, release(env["key"], project="freebird")).status_code == 404
    assert nothing_stored(env)


@pytest.mark.parametrize("chip, board", [("ESP32-C6", "m5stack-cores3"), ("ESP32-S3", "es3c28p")])
def test_a_release_for_another_chip_or_board_is_refused(client, env, chip, board):
    r = publish(client, release(env["key"], chip=chip, board=board))
    assert r.status_code == 400 and "but plonkwave is ESP32-S3 / m5stack-cores3" in r.text
    assert nothing_stored(env)


def test_never_a_downgrade(client, env):
    assert publish(client, release(env["key"], "1.3.0")).status_code == 201
    r = publish(client, release(env["key"], "1.2.9"))
    assert r.status_code == 409 and "never a downgrade" in r.text
    assert client.get("/p/plonkwave/webflash.json").json()["version"] == "1.3.0"


def test_the_same_version_with_different_contents_is_refused(client, env):
    assert publish(client, release(env["key"], "1.2.0")).status_code == 201
    assert publish(client, release(env["key"], "1.2.0")).status_code == 409   # new random images


def test_a_missing_part_is_refused(client, env):
    manifest, signature, firmware, _ = release(env["key"])
    r = client.post("/api/v1/publish", headers={"Authorization": f"Bearer {TOKEN}"}, files={
        "manifest": ("m", manifest), "signature": ("s", signature), "firmware": ("f", firmware)})
    assert r.status_code == 400 and "factory" in r.text


def test_an_oversized_file_is_refused(env, monkeypatch):
    settings = config.Settings(env["settings"].data_dir, TOKEN, env["settings"].trusted_keys, max_file_bytes=4000)
    admin.main(["project", "add", "--id", "plonkwave", "--name", "PlonkWave", "--chip", "ESP32-S3",
                "--board", "m5stack-cores3"])
    client = TestClient(create_app(settings))
    assert publish(client, release(env["key"])).status_code == 413      # factory is 5000 bytes
    assert nothing_stored(env)


# --- serving: only real release files of public projects -------------------------------------------
@pytest.mark.parametrize("path", [
    "/files/plonkwave/1.2.0/../../plonkflash.sqlite3", "/files/plonkwave/1.2.0/%2e%2e%2fplonkflash.sqlite3",
    "/files/plonkwave/1.2.0/other.bin", "/files/plonkwave/9.9.9/PlonkWave-factory-9.9.9.bin",
    "/files/.hidden/1.2.0/factory.bin", "/files/plonkwave/1.2.0/firmware.bin",
    "/files/plonkwave/v1.2.0/factory.bin", "/files/plonkwave/1.2.0.1/factory.bin",
    "/p/nothing-here", "/p/nothing-here/webflash.json", "/ota/v1/plonkwave/nightly/manifest.json",
])
def test_anything_but_a_real_release_file_is_404(client, env, path):
    publish(client, release(env["key"], "1.2.0"))
    assert client.get(path).status_code == 404


def test_logged_out_a_private_project_is_not_served(env):
    """Logged out, a private project is a 404 everywhere (accounts: tests/test_accounts.py)."""
    admin.main(["project", "add", "--id", "secret", "--name", "Secret", "--chip", "ESP32-S3",
                "--board", "m5stack-cores3", "--private"])
    client = TestClient(create_app(env["settings"]))
    assert publish(client, release(env["key"], project="secret")).status_code == 201
    assert "Secret" not in client.get("/").text
    for path in ("/p/secret", "/p/secret/webflash.json", "/files/secret/1.2.0/Secret-factory-1.2.0.bin",
                 "/ota/v1/secret/stable/manifest.json"):
        assert client.get(path).status_code == 404, path


def test_a_project_page_before_any_release(client):
    page = client.get("/p/plonkwave")
    assert page.status_code == 200 and "No release yet" in page.text
    assert "install-button.js" not in page.text
    assert client.get("/p/plonkwave/webflash.json").status_code == 404


# --- the rest --------------------------------------------------------------------------------------
def test_every_response_carries_the_security_headers(client):
    for path in ("/", "/p/plonkwave", "/healthz", "/p/nothing-here"):
        h = client.get(path).headers
        assert "script-src 'self';" in h["content-security-policy"], path
        assert h["x-content-type-options"] == "nosniff"
        assert "frame-ancestors 'none'" in h["content-security-policy"]


def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_the_vendored_flasher_is_there_with_its_licences(client):
    folder = ROOT / "server" / "app" / "static" / "vendor" / ESP_WEB_TOOLS
    for name in ("install-button.js", "LICENSE", "THIRD-PARTY-LICENSES.md", "README.md"):
        assert (folder / name).is_file(), name
    js = client.get(f"/static/vendor/{ESP_WEB_TOOLS}/install-button.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]


def test_the_admin_tool_refuses_bad_or_duplicate_projects(env, capsys):
    admin.main(["project", "add", "--id", "plonkwave", "--name", "PlonkWave", "--chip", "ESP32-S3", "--board", "m5stack-cores3"])
    with pytest.raises(SystemExit, match="already exists"):
        admin.main(["project", "add", "--id", "plonkwave", "--name", "X", "--chip", "ESP32-S3", "--board", "b"])
    with pytest.raises(SystemExit, match="--chip"):
        admin.main(["project", "add", "--id", "other", "--name", "X", "--chip", "esp32s3", "--board", "b"])
    admin.main(["project", "list"])
    assert "plonkwave" in capsys.readouterr().out


def test_the_fonts_are_served_from_here_with_their_licences(client):
    folder = ROOT / "server" / "app" / "static" / "fonts"
    for name in ("Silkscreen-Regular.ttf", "Silkscreen-Bold.ttf", "IBMPlexMono-Regular.ttf",
                 "IBMPlexMono-Medium.ttf", "IBMPlexMono-SemiBold.ttf", "IBMPlexMono-Bold.ttf",
                 "OFL-Silkscreen.txt", "OFL-IBMPlexMono.txt", "Baveuse3D.ttf", "README.md"):
        assert (folder / name).is_file(), name
    assert client.get("/static/fonts/Silkscreen-Bold.ttf").status_code == 200


def test_the_stylesheet_loads_nothing_from_another_site(client):
    css = client.get("/static/site.css").text
    import re
    urls = re.findall(r"url\(([^)]*)\)", css)
    assert urls and all(u.strip("\"'").startswith("/static/") for u in urls), urls
    assert "@import" not in css


def static_hash(path):
    """What static_url puts after ?v=: the first 12 hex digits of the file's sha256."""
    return hashlib.sha256((ROOT / "server" / "app" / "static" / path).read_bytes()).hexdigest()[:12]


def test_pages_link_the_stylesheet_by_its_hash(client):
    # A restyle changes site.css under the same name. With the hash in the URL, a browser that
    # cached the old one can't pair it with the new pages (2026-11-29: the site looked broken
    # until Ctrl+F5).
    link = f'href="/static/site.css?v={static_hash("site.css")}"'
    for path in ("/", "/p/plonkwave"):
        assert link in client.get(path).text, path


def test_static_files_are_always_revalidated(client):
    # Also covers what a page can't put a hash on, such as the fonts site.css loads.
    for path in ("/static/site.css", f"/static/site.css?v={static_hash('site.css')}",
                 "/static/fonts/Silkscreen-Bold.ttf", f"/static/vendor/{ESP_WEB_TOOLS}/install-button.js"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
        assert "script-src 'self';" in r.headers["content-security-policy"], path
    # (Release files keep their own, immutable, caching: see test_a_signed_release_appears_everywhere.)
