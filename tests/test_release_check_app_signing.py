"""
tools/release_check.py for a project whose app carries an ESP-IDF signature (PlonkAdventure, PLAN
Update 4): the check job STAGES the unsigned build; the sign job (`finish`) signs the app, builds
the factory image around it and writes the manifest. End to end, as sign.yml runs it.
"""
import importlib.util
import json

import pytest

from conftest import ROOT
from test_esp_app_sign import C5, C5_LAYOUT, esp_image, espsecure, write_key

spec = importlib.util.spec_from_file_location("release_check", ROOT / "tools" / "release_check.py")
release_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_check)

REPO, MAIN, RUN, VERSION = "PlonkAdventure-client", "c" * 40, 777, "0.3.1"
LAUNCHER, FACTORY = f"PlonkAdventure-Launcher-{VERSION}.bin", f"PlonkAdventure-factory-{VERSION}.bin"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    private, public = write_key(tmp_path, "game")
    projects = tmp_path / "projects.json"
    projects.write_text(json.dumps({"repos": {REPO: {
        "project": "plonkadventure", "name": "PlonkAdventure", "chip": C5, "board": "plonkscanv2",
        "workflow": ".github/workflows/release.yml", "artifact": "release",
        "app_signing": {"scheme": "esp-idf-v2", "pubkey": public, "secret": "PLONKADV_APP_SIGNING_KEY",
                        "keep_clear_from": "0x630000"}}}}))
    monkeypatch.setattr(release_check, "PROJECTS", projects)
    monkeypatch.setenv("APP_KEY", open(private).read())

    build = tmp_path / "build"                      # what the game repo's release.yml uploads
    (build / "parts").mkdir(parents=True)
    (build / LAUNCHER).write_bytes(esp_image(size=40 * 4096))                     # UNSIGNED
    (build / "parts" / "bootloader.bin").write_bytes(esp_image(size=22544))
    (build / "parts" / "partition-table.bin").write_bytes(b"\x01" * 3072)
    (build / "parts" / "ota_data_initial.bin").write_bytes(b"\xff" * 8192)
    (build / "layout.json").write_text(json.dumps({"parts": C5_LAYOUT}))
    (build / "build-info.json").write_text(json.dumps(
        {"project": "plonkadventure", "version": VERSION, "commit": MAIN, "run_id": RUN, "notes": "Rev 2 screen."}))
    return {"tmp": tmp_path, "build": build, "out": tmp_path / "to-sign", "public": public, "private": private}


def stage(s):
    return release_check.stage_app_signing(REPO, RUN, MAIN, s["build"], s["out"])


def test_staging_shows_the_approver_the_inputs_and_writes_no_manifest(setup):
    facts = stage(setup)
    out = setup["out"]
    assert not (out / "manifest.json").exists()
    assert (out / "unsigned" / LAUNCHER).read_bytes() == (setup["build"] / LAUNCHER).read_bytes()
    assert sorted(p.name for p in (out / "parts").iterdir()) == ["bootloader.bin", "ota_data_initial.bin", "partition-table.bin"]
    text = release_check.staged_summary_markdown(REPO, facts)
    for part in (f"Sign {REPO} {VERSION}?", "ESP-IDF signature", "App (unsigned)", "bootloader.bin",
                 "0x20000 APP", "ESP32-C5 / plonkscanv2"):
        assert part in text, part


def test_finish_signs_the_app_builds_the_factory_image_and_the_manifest_verifies(setup, run, tool):
    stage(setup)
    facts = release_check.finish_app_signing(setup["out"], "APP_KEY")
    out = setup["out"]
    assert sorted(p.name for p in out.iterdir()) == sorted(["manifest.json", LAUNCHER, FACTORY])   # nothing left over

    # The Launcher is the signed app: Espressif's espsecure accepts it.
    r = espsecure("verify-signature", "--version", "2", "--keyfile", setup["public"], str(out / LAUNCHER))
    assert r.returncode == 0, r.stdout + r.stderr
    # The factory image holds exactly that signed app where the board boots it, and ends before nvs/creds.
    factory, launcher = (out / FACTORY).read_bytes(), (out / LAUNCHER).read_bytes()
    assert factory[0x20000:0x20000 + len(launcher)] == launcher and len(factory) < 0x630000
    # The manifest describes those final bytes, and signs + verifies like any other release.
    _, m = tool.load_manifest(out / "manifest.json")
    assert (m["project"], m["version"], m["chip"], m["board"]) == ("plonkadventure", VERSION, C5, "plonkscanv2")
    assert m["source"] == {"repo": f"PlonkWorks/{REPO}", "commit": MAIN, "run_id": RUN}
    assert facts["ota"][0] == LAUNCHER and facts["factory"][0] == FACTORY
    manifest_key, manifest_pub = write_key(setup["tmp"], "release")
    assert run("sign", "--manifest", out / "manifest.json", "--out", out / "manifest.sig",
               "--key-file", manifest_key, "--pubkey", manifest_pub) == 0
    assert run("verify", "--manifest", out / "manifest.json", "--sig", out / "manifest.sig",
               "--pubkey", manifest_pub, "--images", out) == 0


def test_the_command_line_runs_both_halves(setup, monkeypatch, tmp_path, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert release_check.main(["manifest", "--repo", REPO, "--run-id", str(RUN), "--head-sha", MAIN,
                               "--images", str(setup["build"]), "--out", str(setup["out"])]) == 0
    assert release_check.main(["finish", "--dir", str(setup["out"]), "--app-key-env", "APP_KEY"]) == 0
    text = summary.read_text()
    assert "App (unsigned)" in text and f"Signed plonkadventure {VERSION}: the final files" in text


def test_a_secret_that_isnt_the_committed_keys_partner_signs_nothing(setup, monkeypatch):
    stage(setup)
    other_private, _ = write_key(setup["tmp"], "stranger")
    monkeypatch.setenv("APP_KEY", open(other_private).read())
    with pytest.raises(release_check.Refused, match="doesn't match"):
        release_check.finish_app_signing(setup["out"], "APP_KEY")
    assert not (setup["out"] / "manifest.json").exists() and not (setup["out"] / LAUNCHER).exists()


def test_no_key_in_the_environment_signs_nothing(setup, monkeypatch):
    stage(setup)
    monkeypatch.delenv("APP_KEY")
    with pytest.raises(release_check.Refused, match="doesn't hold a PEM private key"):
        release_check.finish_app_signing(setup["out"], "APP_KEY")


@pytest.mark.parametrize("break_it, why", [
    (lambda b: (b / FACTORY).write_bytes(b"x"), "must not ship one"),
    (lambda b: (b / LAUNCHER).write_bytes(esp_image(chip_id=0x09)), "not ESP32-C5"),
    (lambda b: (b / "layout.json").unlink(), "no regular file layout.json"),
    (lambda b: (b / "parts" / "ota_data_initial.bin").unlink(), "no regular file ota_data_initial.bin"),
    (lambda b: (b / "layout.json").write_text(json.dumps({"parts": C5_LAYOUT + [{"offset": "0x7000", "file": "x.bin"}]})),
     "isn't an allowed part"),
])
def test_a_build_that_isnt_right_is_refused_before_anyone_approves(setup, break_it, why):
    break_it(setup["build"])
    with pytest.raises(release_check.Refused, match=why):
        stage(setup)


def test_an_already_signed_app_is_refused_at_staging(setup):
    import importlib.util as iu
    sp = iu.spec_from_file_location("eas", ROOT / "tools" / "esp_app_sign.py")
    eas = iu.module_from_spec(sp)
    sp.loader.exec_module(eas)
    signed = eas.sign_app((setup["build"] / LAUNCHER).read_bytes(), setup["private"], setup["public"], C5)
    (setup["build"] / LAUNCHER).write_bytes(signed)
    with pytest.raises(release_check.Refused, match="UNSIGNED"):
        stage(setup)


def test_provenance_hands_the_sign_job_only_this_projects_key_secret(setup):
    from test_release_check import FakeApi, GOOD_RUN   # noqa: F401  (reused shape, different repo below)
    import copy
    run = copy.deepcopy(GOOD_RUN)
    run["repository"] = {"full_name": f"PlonkWorks/{REPO}"}

    class Api:
        def get_json(self, path):
            base = f"/repos/PlonkWorks/{REPO}/actions"
            if path == f"{base}/runs/{RUN}":
                return {**run, "head_sha": MAIN}
            if path.startswith(f"{base}/workflows/release.yml/runs"):
                return {"workflow_runs": [{"id": RUN, "head_sha": MAIN}]}
            if path == f"{base}/runs/{RUN}/artifacts":
                return {"artifacts": [{"name": "release", "expired": False}]}
            raise AssertionError(path)
    facts = release_check.check_provenance(Api(), REPO, RUN)
    assert facts["app_key_secret"] == "PLONKADV_APP_SIGNING_KEY"


def test_the_plonkwave_path_refuses_an_app_signing_project(setup):
    with pytest.raises(release_check.Refused, match="must be signed first"):
        release_check.write_manifest(REPO, RUN, MAIN, setup["build"], setup["out"])
